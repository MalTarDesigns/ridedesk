"""The routes the booking widget calls from a business's website.

Three routes are public and called cross-origin: `GET public-config`,
`POST quotes` and `POST bookings`. This middleware gives them:

- CORS per business. Each business lists its sites in `widget.allowed_origins`;
  the settings may add dev origins for every business. Every other route, the
  owner's included, gets no CORS headers, and no response ever allows
  credentials, so the owner's session cookie is never usable from another site.
- `Vary: Origin` on every response, so a shared cache never serves one site's
  answer to another.
- A rate limit on preflights, and a size cap on request bodies.

The per-address limits on quotes and bookings live in those endpoints, which
know whether the caller is the business's owner (who is never limited).
"""

import re
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import FastAPI, Request, Response, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ridedesk.config.loader import resolve_config
from ridedesk.models import Business
from ridedesk.rate_limit import PublicLimits
from ridedesk.settings import Settings

# The public routes, and the one method each takes.
PUBLIC_ROUTES = re.compile(r"^/v1/businesses/(?P<business_id>[^/]+)/(?P<route>[a-z-]+)$")
PUBLIC_METHODS = {"public-config": "GET", "quotes": "POST", "bookings": "POST"}
PREFLIGHT_MAX_AGE = "600"
# A booking form is a dozen short fields; this leaves plenty of room.
MAX_PUBLIC_BODY = 32 * 1024
# How long a business's allowed origins are reused before being read again.
ORIGINS_TTL_SECONDS = 60.0


class OriginCache:
    """Each business's allowed origins, reused for a short time.

    Every widget call checks its origin, so without this each one would read
    the business and its config overrides. A change to the allowed origins
    takes effect within the TTL.
    """

    def __init__(
        self,
        ttl_seconds: float = ORIGINS_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl = ttl_seconds
        self.clock = clock
        self._entries: dict[str, tuple[float, frozenset[str]]] = {}
        self._lock = threading.Lock()

    def get(self, business_id: str, load: Callable[[str], frozenset[str]]) -> frozenset[str]:
        now = self.clock()
        with self._lock:
            entry = self._entries.get(business_id)
            if entry is not None and entry[0] > now:
                return entry[1]
        origins = load(business_id)
        with self._lock:
            self._entries[business_id] = (now + self.ttl, origins)
        return origins


def client_address(request: Request) -> str:
    """The caller's address. Behind a proxy this is the proxy's (S-18 sets that up)."""
    return request.client.host if request.client else "unknown"


def _load_origins(app: FastAPI) -> Callable[[str], frozenset[str]]:
    def load(business_id: str) -> frozenset[str]:
        settings: Settings = app.state.settings
        try:
            key = uuid.UUID(business_id)
        except ValueError:
            return frozenset()
        with Session(app.state.engine) as session:
            business = session.get(Business, key)
            if business is None:
                return frozenset()
            config = resolve_config(session, business, settings.verticals_dir)
        return frozenset(config.widget.allowed_origins)

    return load


def origin_allowed(app: FastAPI, business_id: str, origin: str) -> bool:
    settings: Settings = app.state.settings
    if origin in settings.cors_dev_origins:
        return True
    cache: OriginCache = app.state.origin_cache
    return origin in cache.get(business_id, _load_origins(app))


async def public_routes(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    match = PUBLIC_ROUTES.match(request.url.path)
    method = PUBLIC_METHODS.get(match["route"]) if match else None
    if match is None or method is None:
        return await call_next(request)
    response = await _answer(request, call_next, match["business_id"], method)
    response.headers.append("Vary", "Origin")
    return response


async def _answer(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
    business_id: str,
    method: str,
) -> Response:
    origin = request.headers.get("origin")

    async def allowed() -> bool:
        if origin is None:
            return False
        return await run_in_threadpool(origin_allowed, request.app, business_id, origin)

    requested = request.headers.get("access-control-request-method")
    if request.method == "OPTIONS" and origin is not None and requested is not None:
        limits: PublicLimits = request.app.state.public_limits
        wait = limits.preflights.take(f"ip:{client_address(request)}", datetime.now(UTC))
        if wait is not None:
            return Response(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS, headers={"Retry-After": str(wait)}
            )
        if requested != method or not await allowed():
            return Response(status_code=status.HTTP_403_FORBIDDEN)
        return Response(
            status_code=status.HTTP_204_NO_CONTENT,
            headers={
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": method,
                "Access-Control-Allow-Headers": "Content-Type",
                "Access-Control-Max-Age": PREFLIGHT_MAX_AGE,
            },
        )

    if request.method == "POST":
        length = request.headers.get("content-length")
        if length is None:
            response = Response(status_code=status.HTTP_411_LENGTH_REQUIRED)
        elif not length.isdigit() or int(length) > MAX_PUBLIC_BODY:
            response = Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
        else:
            response = await call_next(request)
    else:
        response = await call_next(request)
    if origin is not None and request.method == method and await allowed():
        response.headers["Access-Control-Allow-Origin"] = origin
    return response
