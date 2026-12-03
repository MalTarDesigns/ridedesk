"""Quote a trip from a business's pricing rules.

Pure functions: no database, no adapters, no clock. Each rule is its own
function so it can be tested on its own, and `price` combines them. Every line
is rounded to cents (half-up), so the lines always add up to the total.
"""

from dataclasses import dataclass
from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel

from ridedesk.config.schema import Pricing

CENT = Decimal("0.01")

Rule = Literal["base_fare", "per_mile", "hourly", "airport_flat_rate", "after_hours", "gratuity"]


class QuoteLine(BaseModel):
    rule: Rule
    label: str
    amount: Decimal


class Quote(BaseModel):
    currency: str
    lines: list[QuoteLine]
    total: Decimal


@dataclass(frozen=True)
class Trip:
    """What pricing needs to know. `pickup_at` is in the business's timezone."""

    vehicle_class: str | None
    pickup_at: datetime
    miles: Decimal | None
    hours: Decimal | None
    airport: str | None
    # Only read to say which address is missing when there is no distance.
    pickup: str | None = None
    dropoff: str | None = None


class PricingError(ValueError):
    """The trip cannot be priced. `missing` names the inputs that would fix it."""

    def __init__(self, message: str, missing: list[str] | None = None) -> None:
        self.missing = missing or []
        super().__init__(message)


def cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def percent_of(amount: Decimal, percent: Decimal) -> Decimal:
    return cents(amount * percent / 100)


def in_window(moment: time, start: time, end: time) -> bool:
    """Whether a clock time falls in [start, end).

    An end at or before the start runs past midnight, the same rule as opening
    hours, so 22:00 to 06:00 is overnight and equal ends mean all day.
    """
    if start < end:
        return start <= moment < end
    return moment >= start or moment < end


def distance_fare(pricing: Pricing, vehicle_class: str, miles: Decimal) -> list[QuoteLine]:
    return [
        QuoteLine(
            rule="base_fare",
            label=f"Base fare ({vehicle_class})",
            amount=cents(pricing.base_fare[vehicle_class]),
        ),
        QuoteLine(
            rule="per_mile",
            label=f"{miles} miles at {pricing.per_mile} per mile",
            amount=cents(pricing.per_mile * miles),
        ),
    ]


def billed_hours(pricing: Pricing, hours: Decimal) -> Decimal:
    """The hours charged, and held on the calendar: at least the minimum."""
    return max(hours, Decimal(pricing.hourly.minimum_hours))


def hourly_fare(pricing: Pricing, vehicle_class: str, hours: Decimal) -> QuoteLine:
    minimum = pricing.hourly.minimum_hours
    billed = billed_hours(pricing, hours)
    rate = pricing.hourly.rate[vehicle_class]
    label = f"{billed} hours at {rate} per hour"
    if hours < minimum:
        label += f" ({minimum} hour minimum)"
    return QuoteLine(rule="hourly", label=label, amount=cents(rate * billed))


def airport_flat_rate(
    pricing: Pricing, vehicle_class: str, airport: str | None
) -> QuoteLine | None:
    if airport is None:
        return None
    for rate in pricing.airport_flat_rates:
        if rate.airport.casefold() == airport.casefold() and rate.vehicle_class == vehicle_class:
            return QuoteLine(
                rule="airport_flat_rate",
                label=f"Airport flat rate ({rate.airport}, {vehicle_class})",
                amount=cents(rate.amount),
            )
    return None


def after_hours_surcharge(pricing: Pricing, fare: Decimal, pickup: time) -> QuoteLine | None:
    window = pricing.after_hours
    if window is None or not in_window(pickup, window.start, window.end):
        return None
    return QuoteLine(
        rule="after_hours",
        label=f"After-hours surcharge ({window.surcharge_percent}%)",
        amount=percent_of(fare, window.surcharge_percent),
    )


def gratuity(pricing: Pricing, fare: Decimal) -> QuoteLine | None:
    if not pricing.gratuity_percent:
        return None
    return QuoteLine(
        rule="gratuity",
        label=f"Gratuity ({pricing.gratuity_percent}%)",
        amount=percent_of(fare, pricing.gratuity_percent),
    )


def fare_lines(trip: Trip, pricing: Pricing) -> list[QuoteLine]:
    """The fare: hourly when hours are booked, else an airport flat rate, else distance."""
    vehicle_class = trip.vehicle_class
    if vehicle_class is not None:
        if vehicle_class not in pricing.base_fare:
            raise PricingError(f"unknown vehicle class {vehicle_class!r}", ["vehicle_class"])
        if trip.hours is not None:
            return [hourly_fare(pricing, vehicle_class, trip.hours)]
        if flat := airport_flat_rate(pricing, vehicle_class, trip.airport):
            return [flat]
        if trip.miles is not None:
            return distance_fare(pricing, vehicle_class, trip.miles)

    missing = []
    if vehicle_class is None:
        missing.append("vehicle_class")
    if trip.hours is None and trip.miles is None:
        # A distance needs both addresses, so name whichever the request left out.
        # With both given, the distance itself is missing (no route was found).
        addresses = [key for key in ("pickup", "dropoff") if not getattr(trip, key)]
        missing += addresses or ["distance"]
    raise PricingError("not enough to price this trip: " + ", ".join(missing), missing)


def price(trip: Trip, pricing: Pricing) -> Quote:
    lines = fare_lines(trip, pricing)
    fare = sum((line.amount for line in lines), Decimal(0))
    # The surcharge and the gratuity are both a percent of the fare alone.
    extras = [
        after_hours_surcharge(pricing, fare, trip.pickup_at.time()),
        gratuity(pricing, fare),
    ]
    lines += [line for line in extras if line is not None]
    return Quote(
        currency=pricing.currency,
        lines=lines,
        total=sum((line.amount for line in lines), Decimal(0)),
    )
