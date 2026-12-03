"""Turn request details into a priced trip, using the maps adapter for distance."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from ridedesk.adapters.maps import MapsError, MapsProvider, Route
from ridedesk.booking_form import FormError
from ridedesk.config.schema import PICKUP_AT, BusinessConfig
from ridedesk.pricing import PricingError, Quote, Trip, price

logger = logging.getLogger(__name__)

# Maps answers that mean the key or the quota needs fixing: 401 and 403 for a
# missing or refused key, 429 for a spent quota.
URGENT_MAPS_STATUSES = frozenset({401, 403, 429})

# What a customer sees when the distance is unknown. The upstream reason is
# only logged.
DISTANCE_UNKNOWN = "We could not work out the distance. You can still send your request."

# The largest total the bookings' Numeric(10, 2) money columns hold. A larger
# one (a bad geocode times a high per-mile rate) is treated as unpriceable.
MAX_TOTAL = Decimal("99999999.99")
TOTAL_TOO_LARGE = "We could not price this trip. You can still send your request."

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class TripDetails(BaseModel):
    """The inputs pricing, availability and flags read.

    A booking form supplies them under these same keys. A pickup time without
    an offset is read in the business's timezone.
    """

    model_config = ConfigDict(extra="forbid")

    pickup_at: datetime
    vehicle_class: Text | None = None
    pickup: Text | None = None
    dropoff: Text | None = None
    passengers: int | None = Field(default=None, ge=1)
    hours: Decimal | None = Field(default=None, gt=0, le=24)
    airport: Text | None = None


@dataclass(frozen=True)
class PricedTrip:
    trip: Trip
    route: Route | None
    # None when the trip could not be priced; `missing` then says why.
    quote: Quote | None
    missing: list[str]
    problem: str | None


def local_time(moment: datetime, timezone: str) -> datetime:
    """The pickup time in the business's timezone.

    A time with an offset keeps its instant. A time without one is read as a
    local wall-clock time, and two of those are special on the nights the
    clocks change:

    - A time the clocks skip (spring forward, e.g. 02:30) never happens, so it
      is rejected on `pickup_at` rather than silently moved.
    - A time the clocks repeat (fall back, e.g. 01:30) happens twice. We take
      the first one (fold=0, still on summer time); the owner confirms the
      exact time with the customer anyway.
    """
    zone = ZoneInfo(timezone)
    if moment.tzinfo is not None:
        return moment.astimezone(zone)
    local = moment.replace(tzinfo=zone)
    # A skipped time does not survive a round trip through UTC.
    if local.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != moment:
        raise FormError(
            [(PICKUP_AT, "that time does not exist here (the clocks go forward); choose another")]
        )
    return local


def trip_details_from_fields(fields: dict[str, Any]) -> TripDetails:
    """Pick the pricing inputs out of validated form fields."""
    known = {key: value for key, value in fields.items() if key in TripDetails.model_fields}
    try:
        return TripDetails.model_validate(known)
    except ValidationError as error:
        raise FormError([(str(item["loc"][0]), item["msg"]) for item in error.errors()]) from error


def quote_trip(
    details: TripDetails, config: BusinessConfig, maps: MapsProvider, timezone: str
) -> PricedTrip:
    route = None
    if details.pickup and details.dropoff:
        try:
            route = maps.distance(details.pickup, details.dropoff)
        except MapsError as error:
            # Carry on without a distance: an hourly or flat-rate trip still
            # prices, and a distance trip is saved for the owner to follow up.
            # A refused key or a spent quota needs someone to act, so it is an
            # error; no route or an outage is a warning.
            level = logging.ERROR if error.status in URGENT_MAPS_STATUSES else logging.WARNING
            logger.log(level, "no route for a quote: %s", error)
    trip = Trip(
        vehicle_class=details.vehicle_class,
        pickup_at=local_time(details.pickup_at, timezone),
        miles=route.miles if route else None,
        hours=details.hours,
        airport=details.airport,
        pickup=details.pickup,
        dropoff=details.dropoff,
    )
    try:
        quote = price(trip, config.pricing)
    except PricingError as error:
        return PricedTrip(trip, route, None, error.missing, str(error))
    if quote.total > MAX_TOTAL:
        logger.warning("quote total %s is too large to store", quote.total)
        return PricedTrip(trip, route, None, ["total"], TOTAL_TOO_LARGE)
    return PricedTrip(trip, route, quote, [], None)
