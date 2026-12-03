"""Owner accounts, password hashing and login sessions.

The browser holds a random session token in an HttpOnly cookie, and the
database stores only its SHA-256. Chosen over a JWT in localStorage: scripts
cannot read an HttpOnly cookie, so an XSS bug cannot steal the session, and
logging out really ends it because the row is deleted. The cost is one
database read per request, which is nothing at this load.
"""

import base64
import binascii
import hashlib
import hmac
import secrets
import threading
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ridedesk.db import get_session
from ridedesk.models import Business, Owner, OwnerSession
from ridedesk.settings import normalize_origin

# Owner responses: never stored by the browser cache or a shared cache.
NO_STORE = "private, no-store"

SESSION_COOKIE = "rd_session"
# Long, because the owner runs the business from his phone and should not have
# to log in every morning. Logging out ends the session at once.
SESSION_TTL = timedelta(days=30)

# scrypt cost: 2^15 rounds, 32 MiB of memory per hash. The parameters are
# stored with each hash, so raising them later keeps old hashes verifiable.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 1
_SCRYPT_MAXMEM = 64 * 1024 * 1024
# At most this many hashes at once. Each needs 32 MiB and real CPU time, so a
# burst of logins queues here instead of exhausting the server's memory.
_SCRYPT_SLOTS = threading.BoundedSemaphore(4)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _SCRYPT_SLOTS:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=n, r=r, p=p, maxmem=_SCRYPT_MAXMEM, dklen=32
        )


def hash_password(password: str) -> str:
    """Hash with scrypt from the standard library and a random salt."""
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    encoded = [base64.b64encode(part).decode() for part in (salt, digest)]
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${encoded[0]}${encoded[1]}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest, validate=True)
        actual = _scrypt(password, base64.b64decode(salt, validate=True), int(n), int(r), int(p))
    except (ValueError, binascii.Error):
        return False
    return hmac.compare_digest(actual, expected)


# Verified against when the email is unknown, so a wrong email takes as long as
# a wrong password and response times do not reveal which accounts exist.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_owner(session: Session, business: Business, email: str, password: str) -> Owner:
    owner = Owner(
        business_id=business.id,
        email=normalize_email(email),
        password_hash=hash_password(password),
    )
    session.add(owner)
    session.flush()
    return owner


def authenticate(session: Session, email: str, password: str) -> Owner | None:
    owner = session.scalars(select(Owner).where(Owner.email == normalize_email(email))).first()
    if owner is None:
        verify_password(password, _DUMMY_HASH)
        return None
    return owner if verify_password(password, owner.password_hash) else None


def start_session(session: Session, owner: Owner, now: datetime) -> str:
    """Store a new session and return its token, which only the cookie keeps."""
    # Housekeeping: this owner's expired sessions go when a new one starts.
    session.execute(
        delete(OwnerSession).where(
            OwnerSession.owner_id == owner.id, OwnerSession.expires_at <= now
        )
    )
    token = secrets.token_urlsafe(32)
    session.add(
        OwnerSession(
            business_id=owner.business_id,
            owner_id=owner.id,
            token_hash=hash_token(token),
            expires_at=now + SESSION_TTL,
        )
    )
    return token


def end_session(session: Session, token: str) -> None:
    session.execute(delete(OwnerSession).where(OwnerSession.token_hash == hash_token(token)))


def owner_for_token(session: Session, token: str, now: datetime) -> Owner | None:
    return session.scalars(
        select(Owner)
        .join(OwnerSession, OwnerSession.owner_id == Owner.id)
        .where(OwnerSession.token_hash == hash_token(token), OwnerSession.expires_at > now)
    ).first()


def get_optional_owner(
    session: Annotated[Session, Depends(get_session)],
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> Owner | None:
    """The logged-in owner, or None for a public request."""
    return owner_for_token(session, token, datetime.now(UTC)) if token else None


MaybeOwnerDep = Annotated[Owner | None, Depends(get_optional_owner)]


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def check_same_origin(request: Request) -> None:
    """Refuse a write that a browser says came from another site (403).

    Backs up SameSite=Lax, which already stops other sites sending the session
    cookie on a POST. A browser always sends Origin on a cross-site POST, and
    the dashboard is served from the API's own host (the dev server proxies
    /v1 and keeps the Host header) or from a listed owner origin (production's
    reverse proxy), so anything else means another site. Requests
    without Origin are not from a browser page and pass. Bodies must also be
    JSON, which FastAPI enforces and a plain HTML form cannot send.
    """
    if request.method in _SAFE_METHODS:
        return
    if not is_same_origin(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cross-site request refused")


def is_same_origin(request: Request) -> bool:
    """Whether a browser says this request came from the API's own site.

    No Origin means not a browser page, which counts as the same site. Behind
    a reverse proxy the API sees the proxy's Host, so the dashboard's public
    origin is listed in settings (RIDEDESK_OWNER_ORIGINS) instead.
    """
    origin = request.headers.get("origin")
    if origin is None or urlsplit(origin).netloc == request.headers.get("host"):
        return True
    return normalize_origin(origin) in request.app.state.settings.owner_origins


def get_current_owner(request: Request, owner: MaybeOwnerDep) -> Owner:
    """The logged-in owner, or 401. Every dashboard route depends on this."""
    # Marked before any refusal, so a 401 or 404 is not stored either.
    request.state.owner_route = True
    if owner is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    check_same_origin(request)
    return owner


OwnerDep = Annotated[Owner, Depends(get_current_owner)]


def ensure_owns_business(owner: Owner, business_id: uuid.UUID) -> None:
    """404 rather than 403, so another tenant's id is not confirmed to exist."""
    if owner.business_id != business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No business with that id")


def get_owned_business_id(business_id: uuid.UUID, owner: OwnerDep) -> uuid.UUID:
    """The business in the path, once it is known to be the logged-in owner's."""
    ensure_owns_business(owner, business_id)
    return business_id


OwnedBusinessIdDep = Annotated[uuid.UUID, Depends(get_owned_business_id)]


async def no_store_for_owners(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """`Cache-Control: private, no-store` on every response from an owner route.

    Owner data must never sit in a browser cache or a CDN in front of the API
    (Cloudflare caches a `.pdf` path by default, for one). The route is known
    by its use of `get_current_owner`, so a new owner route is covered with no
    list to keep up to date.
    """
    response = await call_next(request)
    if getattr(request.state, "owner_route", False):
        response.headers["Cache-Control"] = NO_STORE
    return response
