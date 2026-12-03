"""Dependencies shared by the API versions."""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from ridedesk.adapters.registry import Adapters
from ridedesk.config.loader import resolve_config
from ridedesk.config.schema import BusinessConfig
from ridedesk.db import get_session
from ridedesk.models import Business
from ridedesk.settings import Settings

SessionDep = Annotated[Session, Depends(get_session)]


def get_adapters(request: Request) -> Adapters:
    adapters: Adapters = request.app.state.adapters
    return adapters


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


AdaptersDep = Annotated[Adapters, Depends(get_adapters)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


def get_business(business_id: uuid.UUID, session: SessionDep) -> Business:
    business = session.get(Business, business_id)
    if business is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No business with that id")
    return business


BusinessDep = Annotated[Business, Depends(get_business)]


def get_config(business: BusinessDep, session: SessionDep, settings: SettingsDep) -> BusinessConfig:
    return resolve_config(session, business, settings.verticals_dir)


ConfigDep = Annotated[BusinessConfig, Depends(get_config)]


def require_owner() -> None:
    """Only the business owner may go on. Owner auth does not exist yet, so nobody may.

    S-5 replaces this with a check of the owner's session. Tests override it.
    """
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner may do this")


def unprocessable(problems: list[tuple[tuple[str, ...], str]]) -> HTTPException:
    """A 422 in the same shape FastAPI uses for its own validation errors."""
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        [{"loc": list(loc), "msg": message, "type": "value_error"} for loc, message in problems],
    )
