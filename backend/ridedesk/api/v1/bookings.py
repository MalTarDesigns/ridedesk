import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict

from ridedesk.api.deps import (
    AdaptersDep,
    BusinessDep,
    ConfigDep,
    SessionDep,
    unprocessable,
)
from ridedesk.availability import is_available, ride_window
from ridedesk.booking_form import FormError, validate_fields
from ridedesk.config.schema import PICKUP_AT
from ridedesk.flags import Flag, FlagFacts, evaluate_flags
from ridedesk.models import Booking, BookingSource, BookingStatus
from ridedesk.pricing import Quote, billed_hours
from ridedesk.quoting import local_time, quote_trip, trip_details_from_fields

router = APIRouter(tags=["bookings"])

JsonScalar = str | int | float | bool | None


class BookingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Phone bookings are the owner's: refused until owner auth exists (S-5).
    source: BookingSource = BookingSource.ONLINE
    # Keyed by the business's configured form fields.
    fields: dict[str, JsonScalar]


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_id: uuid.UUID
    source: BookingSource
    status: BookingStatus
    pickup_at: datetime
    fields: dict[str, Any]
    quote: Quote | None
    flags: list[Flag]
    driver_id: uuid.UUID | None
    created_at: datetime
    first_response_at: datetime | None
    approved_at: datetime | None


@router.post(
    "/businesses/{business_id}/bookings",
    status_code=status.HTTP_201_CREATED,
    response_model=BookingOut,
    responses={
        status.HTTP_403_FORBIDDEN: {"description": "Only the owner may enter a phone booking"},
        status.HTTP_404_NOT_FOUND: {"description": "No business with that id"},
        status.HTTP_409_CONFLICT: {"description": "The business is not free at that time"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "A field does not fit the business's form; each problem names it"
        },
    },
)
def create_booking(
    body: BookingCreate,
    business: BusinessDep,
    config: ConfigDep,
    adapters: AdaptersDep,
    session: SessionDep,
) -> BookingOut:
    """Save a booking request for the owner to review.

    A request that cannot be priced is still saved, without a quote and with a
    `missing_info` flag, so the owner can follow up instead of losing it.
    """
    if body.source == BookingSource.PHONE:
        # S-5 adds owner auth and lets the logged-in owner through.
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner may enter a phone booking")

    try:
        fields = validate_fields(config.form_fields, body.fields)
        details = trip_details_from_fields(fields)
        pickup_at = local_time(details.pickup_at, business.timezone)
    except FormError as error:
        raise unprocessable(
            [(("body", "fields", key), message) for key, message in error.problems]
        ) from error

    now = datetime.now(UTC)
    if pickup_at <= now:
        raise unprocessable([(("body", "fields", PICKUP_AT), "choose a time in the future")])

    priced = quote_trip(details, config, adapters.maps, business.timezone)

    window = ride_window(
        pickup_at,
        priced.route.minutes if priced.route else None,
        billed_hours(config.pricing, details.hours) if details.hours else None,
    )
    if not is_available(adapters.calendar, business.id, window):
        raise HTTPException(status.HTTP_409_CONFLICT, "That time is not available")

    flags = evaluate_flags(
        FlagFacts(
            pickup_at=pickup_at,
            passengers=details.passengers,
            miles=priced.route.miles if priced.route else None,
            missing=priced.missing,
        ),
        config,
        now,
    )
    booking = Booking(
        business_id=business.id,
        source=body.source,
        status=BookingStatus.REQUESTED,
        pickup_at=pickup_at,
        fields=fields,
        quote=priced.quote.model_dump(mode="json") if priced.quote else None,
        quote_total=priced.quote.total if priced.quote else None,
        flags=[flag.model_dump() for flag in flags],
    )
    session.add(booking)
    session.commit()
    return BookingOut.model_validate(booking)
