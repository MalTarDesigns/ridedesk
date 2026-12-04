import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ridedesk.auth import (
    SESSION_COOKIE,
    SESSION_TTL,
    OwnerDep,
    authenticate,
    check_same_origin,
    end_session,
    normalize_email,
    start_session,
)
from ridedesk.db import get_session
from ridedesk.login_throttle import LoginThrottle
from ridedesk.models import Business
from ridedesk.settings import Settings

router = APIRouter(prefix="/auth", tags=["auth"])

SessionDep = Annotated[Session, Depends(get_session)]


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class Me(BaseModel):
    email: str
    business_id: uuid.UUID
    business_name: str
    timezone: str


@router.post(
    "/login",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(check_same_origin)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Email or password is incorrect"},
        status.HTTP_403_FORBIDDEN: {"description": "Sent from another site"},
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "description": "Too many failed logins for this email or address; see Retry-After"
        },
    },
)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    current: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> None:
    """Start a session and set it as an HttpOnly cookie.

    After 10 failures in 15 minutes for one email, or from one address, login
    answers 429 until the oldest failure is 15 minutes old.
    """
    throttle: LoginThrottle = request.app.state.login_throttle
    now = datetime.now(UTC)
    address = request.client.host if request.client else "unknown"
    keys = (f"email:{normalize_email(body.email)}", f"ip:{address}")
    wait = throttle.retry_after(keys, now)
    if wait is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many attempts. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    owner = authenticate(session, body.email, body.password)
    if owner is None:
        throttle.record_failure(keys, now)
        # One message for both cases, so the form does not reveal which emails exist.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect")
    # Clearing the address too lets a real owner who mistyped carry on; the
    # per-email count still bounds guesses against any one account.
    throttle.clear(keys)
    if current:
        # A browser holds one session: the one it had ends when a new one starts.
        end_session(session, current)
    token = start_session(session, owner, now)
    session.commit()
    settings: Settings = request.app.state.settings
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(check_same_origin)],
    responses={status.HTTP_403_FORBIDDEN: {"description": "Sent from another site"}},
)
def logout(
    response: Response,
    session: SessionDep,
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> None:
    """End the session on the server and clear the cookie. Safe to call twice."""
    if token:
        end_session(session, token)
        session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me", response_model=Me)
def me(owner: OwnerDep, session: SessionDep) -> Me:
    business = session.get_one(Business, owner.business_id)
    return Me(
        email=owner.email,
        business_id=business.id,
        business_name=business.name,
        timezone=business.timezone,
    )
