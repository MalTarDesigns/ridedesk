"""Check, price and flag a booking request.

The same steps run for a new request and for the owner's edit before he
approves it, so an edited booking is held to exactly the rules a new one is.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ridedesk.adapters.maps import MapsProvider
from ridedesk.availability import ride_window
from ridedesk.booking_form import FormError, validate_fields
from ridedesk.config.schema import PICKUP_AT, BusinessConfig
from ridedesk.flags import Flag, FlagFacts, evaluate_flags
from ridedesk.pricing import Quote, billed_hours
from ridedesk.quoting import (
    PricedTrip,
    TripDetails,
    local_time,
    quote_trip,
    trip_details_from_fields,
)


@dataclass(frozen=True)
class Assessment:
    fields: dict[str, Any]
    # In the business's timezone.
    pickup_at: datetime
    # None when the request lacks what pricing needs; a `missing_info` flag says so.
    quote: Quote | None
    flags: list[Flag]
    # The time the ride holds on the calendar once it is confirmed.
    window: tuple[datetime, datetime]


def trip_window(
    pickup_at: datetime, priced: PricedTrip, details: TripDetails, config: BusinessConfig
) -> tuple[datetime, datetime]:
    """The time a ride holds the calendar, the same for a preview, a save and an approval."""
    return ride_window(
        pickup_at,
        priced.route.minutes if priced.route else None,
        billed_hours(config.pricing, details.hours) if details.hours else None,
    )


def assess_request(
    submitted: dict[str, Any],
    config: BusinessConfig,
    maps: MapsProvider,
    timezone: str,
    now: datetime,
) -> Assessment:
    """Validate the fields against the form, price the trip and compute its flags.

    Raises FormError, by field key, when a field does not fit the form or the
    pickup time is not in the future.
    """
    fields = validate_fields(config.form_fields, submitted)
    details = trip_details_from_fields(fields)
    pickup_at = local_time(details.pickup_at, timezone)
    if pickup_at <= now:
        raise FormError([(PICKUP_AT, "choose a time in the future")])

    priced = quote_trip(details, config, maps, timezone)
    window = trip_window(pickup_at, priced, details, config)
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
    return Assessment(
        fields=fields, pickup_at=pickup_at, quote=priced.quote, flags=flags, window=window
    )
