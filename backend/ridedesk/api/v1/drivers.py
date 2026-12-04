"""The owner's drivers, and assigning one to a ride. Owner only."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, BeforeValidator, ConfigDict, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ridedesk.adapters.messages import Disabled
from ridedesk.api.deps import AdaptersDep, ConfigDep, SessionDep, unprocessable
from ridedesk.api.v1.bookings import BookingOut, booking_out, owned_booking
from ridedesk.auth import OwnedBusinessIdDep
from ridedesk.booking_form import MAX_EMAIL
from ridedesk.drivers import LIVE
from ridedesk.messages import DriverContact, MessageError, send_driver_details
from ridedesk.models import Booking, Channel, Driver, MessageStatus

router = APIRouter(tags=["drivers"])


def _blank_is_none(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        return None
    return value


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
# Digits with the usual separators, an optional leading + or (, 7 to 25 characters.
# The dashboard's driver form uses the same pattern.
PHONE_PATTERN = r"^\+?[0-9(][0-9 ().-]{6,24}$"
Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=PHONE_PATTERN)]
# A light check only: the owner types it in, and S-11 sends to it.
EmailText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, max_length=MAX_EMAIL, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
Email = Annotated[EmailText | None, BeforeValidator(_blank_is_none)]


class DriverIn(BaseModel):
    """A driver as the owner writes it. Editing sends the whole driver back."""

    model_config = ConfigDict(extra="forbid")

    name: Name
    phone: Phone
    email: Email = None
    # Deactivating, never deleting, keeps past rides pointing at their driver.
    active: bool = True


class DriverOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    phone: str
    email: str | None
    active: bool


class DriverSaved(DriverOut):
    # Upcoming live rides he is still on, so deactivating him can say they need someone else.
    upcoming_rides: int


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Null takes the driver off the ride.
    driver_id: uuid.UUID | None


_OWNER_ONLY: dict[int | str, dict[str, Any]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
    status.HTTP_404_NOT_FOUND: {"description": "Not the logged-in owner's business, or no such id"},
}


def _owned_driver(session: Session, business_id: uuid.UUID, driver_id: uuid.UUID) -> Driver:
    driver = session.get(Driver, driver_id)
    if driver is None or driver.business_id != business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such driver")
    return driver


@router.get("/businesses/{business_id}/drivers", responses=_OWNER_ONLY)
def list_drivers(business_id: OwnedBusinessIdDep, session: SessionDep) -> list[DriverOut]:
    """Every driver, deactivated ones included, active first and then by name."""
    rows = session.scalars(
        select(Driver)
        .where(Driver.business_id == business_id)
        .order_by(Driver.active.desc(), Driver.name, Driver.id)
    )
    return [DriverOut.model_validate(row) for row in rows]


@router.post(
    "/businesses/{business_id}/drivers",
    status_code=status.HTTP_201_CREATED,
    responses=_OWNER_ONLY,
)
def add_driver(body: DriverIn, business_id: OwnedBusinessIdDep, session: SessionDep) -> DriverOut:
    driver = Driver(business_id=business_id, **body.model_dump())
    session.add(driver)
    session.commit()
    return DriverOut.model_validate(driver)


@router.put("/businesses/{business_id}/drivers/{driver_id}", responses=_OWNER_ONLY)
def update_driver(
    body: DriverIn, business_id: OwnedBusinessIdDep, driver_id: uuid.UUID, session: SessionDep
) -> DriverSaved:
    """Edit a driver, or deactivate or reactivate one with `active`.

    `upcoming_rides` counts the live rides still ahead that he is on. After a
    deactivation they show as needing a driver until the owner reassigns them.
    """
    driver = _owned_driver(session, business_id, driver_id)
    for key, value in body.model_dump().items():
        setattr(driver, key, value)
    session.commit()
    upcoming = session.scalar(
        select(func.count())
        .select_from(Booking)
        .where(
            Booking.business_id == business_id,
            Booking.driver_id == driver.id,
            Booking.status.in_(LIVE),
            Booking.pickup_at > datetime.now(UTC),
        )
    )
    return DriverSaved.model_validate(
        {**DriverOut.model_validate(driver).model_dump(), "upcoming_rides": upcoming or 0}
    )


@router.put(
    "/businesses/{business_id}/bookings/{booking_id}/driver",
    responses={
        **_OWNER_ONLY,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "The driver is not one of this business's active drivers"
        },
    },
)
def assign_driver(
    body: Assignment,
    business_id: OwnedBusinessIdDep,
    booking_id: uuid.UUID,
    config: ConfigDep,
    session: SessionDep,
) -> BookingOut:
    """Put a driver on a ride, change him, or take him off with `null`."""
    booking = owned_booking(session, business_id, booking_id)
    if body.driver_id is not None:
        # Locked until the commit, so a deactivation saved at the same moment
        # cannot slip in between this check and the assignment.
        driver = session.get(Driver, body.driver_id, with_for_update=True)
        if driver is None or driver.business_id != business_id or not driver.active:
            raise unprocessable([(("body", "driver_id"), "choose one of your active drivers")])
    booking.driver_id = body.driver_id
    session.commit()
    return booking_out(booking, config, datetime.now(UTC))


class DriverDetailsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: Channel


class DriverDetailsResult(BaseModel):
    """Whether the ride details reached the driver. Not sending never fails the request."""

    sent: bool
    # A fixed sentence for the owner per cause. A provider's own error text stays
    # on the stored message (`messages.error`), not here.
    problem: str | None


_CHANNEL_WORD = {Channel.SMS: "text", Channel.EMAIL: "email"}
_NO_CONTACT = {
    Channel.SMS: "The driver has no phone number.",
    Channel.EMAIL: "The driver has no email address.",
}
_TURNED_OFF = {
    Channel.SMS: "Sending texts is turned off.",
    Channel.EMAIL: "Sending email is turned off.",
}


def _not_sent(problem: str) -> DriverDetailsResult:
    return DriverDetailsResult(sent=False, problem=problem)


@router.post(
    "/businesses/{business_id}/bookings/{booking_id}/driver/details",
    responses={
        **_OWNER_ONLY,
        status.HTTP_403_FORBIDDEN: {"description": "Sent from another site"},
        status.HTTP_409_CONFLICT: {
            "description": "No driver, a deactivated driver, or a ride that is not coming up"
        },
    },
)
def send_ride_details_to_driver(
    body: DriverDetailsRequest,
    business_id: OwnedBusinessIdDep,
    booking_id: uuid.UUID,
    config: ConfigDep,
    adapters: AdaptersDep,
    session: SessionDep,
) -> DriverDetailsResult:
    """Send the assigned driver the ride details by SMS or email, when the owner asks."""
    booking = owned_booking(session, business_id, booking_id)
    if booking.driver_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Assign a driver first")
    driver = session.get_one(Driver, booking.driver_id)
    if not driver.active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Reassign this ride first")
    if booking.status not in LIVE or booking.pickup_at <= datetime.now(UTC):
        raise HTTPException(status.HTTP_409_CONFLICT, "This ride is not coming up")

    channel = body.channel
    contact = DriverContact(name=driver.name, phone=driver.phone, email=driver.email)
    if not (contact.phone if channel == Channel.SMS else contact.email):
        return _not_sent(_NO_CONTACT[channel])
    if isinstance(adapters.sms if channel == Channel.SMS else adapters.email, Disabled):
        return _not_sent(_TURNED_OFF[channel])
    try:
        message = send_driver_details(session, adapters, config, booking, contact, channel)
    except MessageError:
        # Both causes are checked above; this covers any new one without a raw text.
        return _not_sent(f"The {_CHANNEL_WORD[channel]} could not be sent.")
    if message.status != MessageStatus.SENT:
        return _not_sent(f"The {_CHANNEL_WORD[channel]} could not be sent. Try again later.")
    return DriverDetailsResult(sent=True, problem=None)
