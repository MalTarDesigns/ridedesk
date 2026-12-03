from typing import Any

from fastapi import APIRouter, HTTPException, status

from ridedesk.api.deps import SessionDep, SettingsDep, unprocessable
from ridedesk.auth import OwnedBusinessIdDep
from ridedesk.config.errors import StaleConfigError
from ridedesk.models import Business
from ridedesk.owner_settings import (
    OwnerSettings,
    SettingsError,
    SettingsUpdate,
    read_settings,
    save_settings,
)

router = APIRouter(tags=["settings"])

OWNER_ONLY: dict[int | str, dict[str, Any]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
    status.HTTP_404_NOT_FOUND: {"description": "Not the logged-in owner's business"},
}


@router.get(
    "/businesses/{business_id}/settings", response_model=OwnerSettings, responses=OWNER_ONLY
)
def get_settings(
    business_id: OwnedBusinessIdDep, session: SessionDep, settings: SettingsDep
) -> OwnerSettings:
    """The owner's editable settings: prices, payment handles, hours and messages."""
    business = session.get_one(Business, business_id)
    return read_settings(session, business, settings.verticals_dir)


@router.put(
    "/businesses/{business_id}/settings",
    response_model=OwnerSettings,
    responses={
        **OWNER_ONLY,
        status.HTTP_409_CONFLICT: {
            "description": "Settings were saved elsewhere since `version`; reload and retry"
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "A value was rejected; each problem names its field. Nothing is saved"
        },
    },
)
def put_settings(
    update: SettingsUpdate,
    business_id: OwnedBusinessIdDep,
    session: SessionDep,
    settings: SettingsDep,
) -> OwnerSettings:
    """Save the settings sections, if the merged config is valid and `version` is current."""
    business = session.get_one(Business, business_id)
    try:
        saved = save_settings(session, business, update, settings.verticals_dir)
    except SettingsError as error:
        raise unprocessable(
            [(("body", *path), message) for path, message in error.fields]
        ) from error
    except StaleConfigError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "These settings were changed since they were loaded. Reload them and try again.",
        ) from error
    session.commit()
    return saved
