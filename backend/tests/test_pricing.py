"""One table-driven test per pricing rule, then how the rules combine."""

from dataclasses import replace
from datetime import datetime, time
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from ridedesk.config.schema import Pricing
from ridedesk.pricing import (
    PricingError,
    Trip,
    after_hours_surcharge,
    airport_flat_rate,
    billed_hours,
    distance_fare,
    gratuity,
    hourly_fare,
    in_window,
    price,
)

NY = ZoneInfo("America/New_York")
NOON = datetime(2027, 1, 4, 12, 0, tzinfo=NY)


def pricing(**changes: object) -> Pricing:
    data: dict[str, object] = {
        "currency": "USD",
        "base_fare": {"sedan": "50.00", "suv": "80.00"},
        "per_mile": "3.00",
        "hourly": {"rate": {"sedan": "75.00", "suv": "95.00"}, "minimum_hours": 2},
        "airport_flat_rates": [
            {"airport": "JFK", "vehicle_class": "sedan", "amount": "120.00"},
            {"airport": "JFK", "vehicle_class": "suv", "amount": "150.00"},
        ],
        "after_hours": {"start": "22:00", "end": "06:00", "surcharge_percent": "15"},
        "gratuity_percent": "20",
    }
    data.update(changes)
    return Pricing.model_validate(data)


BASE_TRIP = Trip(vehicle_class="sedan", pickup_at=NOON, miles=Decimal(10), hours=None, airport=None)


def trip(**changes: Any) -> Trip:
    return replace(BASE_TRIP, **changes)


def money(value: str) -> Decimal:
    return Decimal(value)


@pytest.mark.parametrize(
    ("vehicle_class", "expected_base"),
    [("sedan", "50.00"), ("suv", "80.00")],
)
def test_base_fare_comes_from_the_vehicle_class(vehicle_class: str, expected_base: str) -> None:
    lines = distance_fare(pricing(), vehicle_class, Decimal(0))

    assert [(line.rule, line.amount) for line in lines] == [
        ("base_fare", money(expected_base)),
        ("per_mile", money("0.00")),
    ]


@pytest.mark.parametrize(
    ("miles", "per_mile", "expected"),
    [
        (Decimal(10), "3.00", "30.00"),
        (Decimal("12.5"), "3.00", "37.50"),
        (Decimal("0.333"), "3.00", "1.00"),  # 0.999 rounds half-up to cents
        (Decimal("7.25"), "2.10", "15.23"),  # 15.225 rounds up, not to even
    ],
)
def test_per_mile_charges_every_mile(miles: Decimal, per_mile: str, expected: str) -> None:
    lines = distance_fare(pricing(per_mile=per_mile), "sedan", miles)

    assert lines[1].rule == "per_mile"
    assert lines[1].amount == money(expected)


@pytest.mark.parametrize(
    ("hours", "expected", "label_mentions_minimum"),
    [
        (Decimal(1), "150.00", True),  # below the 2 hour minimum
        (Decimal(2), "150.00", False),
        (Decimal("3.5"), "262.50", False),
        (Decimal(5), "375.00", False),
    ],
)
def test_hourly_charges_at_least_the_minimum_hours(
    hours: Decimal, expected: str, label_mentions_minimum: bool
) -> None:
    line = hourly_fare(pricing(), "sedan", hours)

    assert line.rule == "hourly"
    assert line.amount == money(expected)
    assert ("minimum" in line.label) is label_mentions_minimum


@pytest.mark.parametrize(
    ("airport", "vehicle_class", "expected"),
    [
        ("JFK", "sedan", "120.00"),
        ("JFK", "suv", "150.00"),
        ("jfk", "sedan", "120.00"),  # airport codes match case-insensitively
        ("LGA", "sedan", None),  # no flat rate for this airport
        (None, "sedan", None),
    ],
)
def test_airport_flat_rate_matches_airport_and_vehicle_class(
    airport: str | None, vehicle_class: str, expected: str | None
) -> None:
    line = airport_flat_rate(pricing(), vehicle_class, airport)

    if expected is None:
        assert line is None
    else:
        assert line is not None
        assert line.rule == "airport_flat_rate"
        assert line.amount == money(expected)


@pytest.mark.parametrize(
    ("pickup", "fare", "expected"),
    [
        (time(12, 0), "100.00", None),  # midday
        (time(21, 59), "100.00", None),  # one minute before the window
        (time(22, 0), "100.00", "15.00"),  # the start is inside
        (time(2, 30), "100.00", "15.00"),  # past midnight
        (time(5, 59), "100.00", "15.00"),
        (time(6, 0), "100.00", None),  # the end is outside
        (time(23, 0), "33.33", "5.00"),  # 4.9995 rounds half-up to cents
    ],
)
def test_after_hours_surcharge_applies_inside_the_window(
    pickup: time, fare: str, expected: str | None
) -> None:
    line = after_hours_surcharge(pricing(), money(fare), pickup)

    if expected is None:
        assert line is None
    else:
        assert line is not None
        assert line.rule == "after_hours"
        assert line.amount == money(expected)


def test_no_after_hours_window_means_no_surcharge() -> None:
    assert after_hours_surcharge(pricing(after_hours=None), money("100"), time(23)) is None


@pytest.mark.parametrize(
    ("start", "end", "inside", "outside"),
    [
        (time(9), time(17), [time(9), time(16, 59)], [time(17), time(8, 59)]),
        (time(22), time(6), [time(22), time(0), time(5, 59)], [time(6), time(21, 59)]),
        (time(0), time(0), [time(0), time(12), time(23, 59)], []),  # equal ends: all day
    ],
)
def test_windows_may_run_past_midnight(
    start: time, end: time, inside: list[time], outside: list[time]
) -> None:
    assert all(in_window(t, start, end) for t in inside)
    assert not any(in_window(t, start, end) for t in outside)


@pytest.mark.parametrize(
    ("percent", "fare", "expected"),
    [
        ("20", "100.00", "20.00"),
        ("18", "65.55", "11.80"),  # 11.799 rounds to cents
        ("15", "0.10", "0.02"),  # 0.015 rounds half-up
        ("0", "100.00", None),  # no gratuity line at 0%
    ],
)
def test_gratuity_is_a_percent_of_the_fare(percent: str, fare: str, expected: str | None) -> None:
    line = gratuity(pricing(gratuity_percent=percent), money(fare))

    if expected is None:
        assert line is None
    else:
        assert line is not None
        assert line.rule == "gratuity"
        assert line.amount == money(expected)


@pytest.mark.parametrize(
    ("changes", "rules", "total"),
    [
        # 50 base + 30 mileage, 20% gratuity on 80
        ({}, ["base_fare", "per_mile", "gratuity"], "96.00"),
        # hourly wins over the airport when both are given
        (
            {"hours": Decimal(3), "airport": "JFK"},
            ["hourly", "gratuity"],
            "270.00",
        ),
        # flat rate replaces base and mileage; no distance needed
        ({"airport": "JFK", "miles": None}, ["airport_flat_rate", "gratuity"], "144.00"),
        # after hours: 80 fare, 12.00 surcharge, gratuity on the fare only (16.00)
        (
            {"pickup_at": datetime(2027, 1, 4, 23, 30, tzinfo=NY)},
            ["base_fare", "per_mile", "after_hours", "gratuity"],
            "108.00",
        ),
    ],
)
def test_price_combines_the_rules(changes: dict[str, Any], rules: list[str], total: str) -> None:
    quote = price(trip(**changes), pricing())

    assert [line.rule for line in quote.lines] == rules
    assert quote.total == money(total)
    assert quote.total == sum(line.amount for line in quote.lines)
    assert quote.currency == "USD"


def test_after_hours_uses_the_local_pickup_time() -> None:
    # 04:30 UTC is 23:30 the evening before in New York, inside the window.
    utc_pickup = datetime(2027, 1, 5, 4, 30, tzinfo=ZoneInfo("UTC")).astimezone(NY)

    quote = price(trip(pickup_at=utc_pickup), pricing())

    assert "after_hours" in [line.rule for line in quote.lines]


@pytest.mark.parametrize(
    ("changes", "missing"),
    [
        ({"miles": None, "pickup": "1 Main St"}, ["dropoff"]),
        ({"miles": None, "dropoff": "500 Park Ave"}, ["pickup"]),
        ({"miles": None}, ["pickup", "dropoff"]),
        # Both addresses, but no distance between them (the maps lookup failed).
        ({"miles": None, "pickup": "1 Main St", "dropoff": "500 Park Ave"}, ["distance"]),
        ({"vehicle_class": None}, ["vehicle_class"]),
        ({"vehicle_class": None, "miles": None}, ["vehicle_class", "pickup", "dropoff"]),
    ],
)
def test_price_names_what_it_is_missing(changes: dict[str, Any], missing: list[str]) -> None:
    with pytest.raises(PricingError) as raised:
        price(trip(**changes), pricing())

    assert raised.value.missing == missing


def test_an_unknown_vehicle_class_cannot_be_priced() -> None:
    with pytest.raises(PricingError, match="unknown vehicle class 'limo'"):
        price(trip(vehicle_class="limo"), pricing())


@pytest.mark.parametrize(("hours", "billed"), [("1", "2"), ("2", "2"), ("3.5", "3.5")])
def test_billed_hours_are_at_least_the_minimum(hours: str, billed: str) -> None:
    assert billed_hours(pricing(), Decimal(hours)) == Decimal(billed)
