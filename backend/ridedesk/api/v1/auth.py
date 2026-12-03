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
    end_session,
    start_session,
)
from ridedesk.db import get_session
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
    responses={status.HTTP_401_UNAUTHORIZED: {"description": "Email or password is incorrect"}},
)
def login(body: LoginRequest, request: Request, response: Response, session: SessionDep) -> None:
    """Start a session and set it as an HttpOnly cookie."""
    owner = authenticate(session, body.email, body.password)
    if owner is None:
        # One message for both cases, so the form does not reveal which emails exist.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect")
    token = start_session(session, owner, datetime.now(UTC))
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


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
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
