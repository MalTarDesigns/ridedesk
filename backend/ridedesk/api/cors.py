"""CORS for the booking widget, per business.

The widget runs on the business's own website and calls three public routes.
Each business lists its sites in `widget.allowed_origins`; the settings add a
dev default for the local test pages. Every other route, the owner's included,
gets no CORS headers, and no response ever allows credentials, so the owner's
session cookie is never usable from another site.
"""

import re
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ridedesk.config.loader import resolve_config
from ridedesk.models import Business
from ridedesk.settings import Settings

# The public routes the widget calls, and the one method each takes.
PUBLIC_ROUTES = re.compile(r"^/v1/businesses/(?P<business_id>[^/]+)/(?P<route>[a-z-]+)$")
PUBLIC_METHODS = {"public-config": "GET", "quotes": "POST", "bookings": "POST"}
PREFLIGHT_MAX_AGE = "600"


def origin_allowed(app: FastAPI, business_id: str, origin: str) -> bool:
    settings: Settings = app.state.settings
    if origin in settings.cors_dev_origins:
        return True
    try:
        key = uuid.UUID(business_id)
    except ValueError:
        return False
    with Session(app.state.engine) as session:
        business = session.get(Business, key)
        if business is None:
            return False
        config = resolve_config(session, business, settings.verticals_dir)
    return origin in config.widget.allowed_origins


async def widget_cors(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    origin = request.headers.get("origin")
    match = PUBLIC_ROUTES.match(request.url.path)
    method = PUBLIC_METHODS.get(match["route"]) if match else None
    if origin is None or match is None or method is None:
        return await call_next(request)

    requested = request.headers.get("access-control-request-method")
    if request.method == "OPTIONS" and requested is not None:
        allowed = requested == method and await run_in_threadpool(
            origin_allowed, request.app, match["business_id"], origin
        )
        if not allowed:
            return Response(status_code=status.HTTP_403_FORBIDDEN, headers={"Vary": "Origin"})
        return Response(
            status_code=status.HTTP_204_NO_CONTENT,
            headers={
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": method,
                "Access-Control-Allow-Headers": "Content-Type",
                "Access-Control-Max-Age": PREFLIGHT_MAX_AGE,
                "Vary": "Origin",
            },
        )

    response = await call_next(request)
    response.headers.append("Vary", "Origin")
    if request.method == method and await run_in_threadpool(
        origin_allowed, request.app, match["business_id"], origin
    ):
        response.headers["Access-Control-Allow-Origin"] = origin
    return response
