"""One table-driven test per flag rule. Thresholds come from the config."""

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from ridedesk.config import validate_config
from ridedesk.config.schema import BusinessConfig
from ridedesk.flags import FlagFacts, evaluate_flags
from tests.factories import minimal_config

NY = ZoneInfo("America/New_York")
NOW = datetime(2027, 1, 4, 9, 0, tzinfo=NY)
# Thresholds in the factory config: 6 passengers, 12 hours, 100 miles,
# after hours from 22:00 to 06:00.
CONFIG = validate_config(minimal_config(), source="test")

CALM = FlagFacts(
    pickup_at=NOW + timedelta(days=3, hours=3),  # noon, three days out
    passengers=2,
    miles=Decimal(20),
    missing=[],
)


def keys(config: BusinessConfig = CONFIG, **changes: Any) -> list[str]:
    return [flag.key for flag in evaluate_flags(replace(CALM, **changes), config, NOW)]


def test_an_ordinary_trip_raises_no_flags() -> None:
    assert keys() == []


@pytest.mark.parametrize(
    ("passengers", "flagged"),
    [(None, False), (5, False), (6, True), (12, True)],
)
def test_large_group_at_or_above_the_threshold(passengers: int | None, flagged: bool) -> None:
    assert ("large_group" in keys(passengers=passengers)) is flagged


@pytest.mark.parametrize(
    ("hours_away", "flagged"),
    [(Decimal("11.9"), True), (Decimal(12), False), (Decimal(1), True), (Decimal(72), False)],
)
def test_last_minute_when_pickup_is_closer_than_the_threshold(
    hours_away: Decimal, flagged: bool
) -> None:
    pickup_at = NOW + timedelta(hours=float(hours_away))

    assert ("last_minute" in keys(pickup_at=pickup_at)) is flagged


@pytest.mark.parametrize(
    ("miles", "flagged"),
    [(None, False), (Decimal("99.9"), False), (Decimal(100), True), (Decimal(250), True)],
)
def test_long_distance_at_or_above_the_threshold(miles: Decimal | None, flagged: bool) -> None:
    assert ("long_distance" in keys(miles=miles)) is flagged


@pytest.mark.parametrize(
    ("hour", "flagged"),
    [(12, False), (21, False), (22, True), (3, True), (6, False)],
)
def test_after_hours_uses_the_pricing_window(hour: int, flagged: bool) -> None:
    pickup_at = datetime(2027, 1, 10, hour, 0, tzinfo=NY)

    assert ("after_hours" in keys(pickup_at=pickup_at)) is flagged


def test_no_after_hours_window_means_no_after_hours_flag() -> None:
    data = minimal_config()
    data["pricing"]["after_hours"] = None
    config = validate_config(data, source="test")

    assert keys(config, pickup_at=datetime(2027, 1, 10, 23, 0, tzinfo=NY)) == []


@pytest.mark.parametrize(
    ("missing", "flagged"),
    [([], False), (["dropoff"], True), (["vehicle_class", "dropoff"], True)],
)
def test_missing_info_when_the_trip_could_not_be_priced(missing: list[str], flagged: bool) -> None:
    assert ("missing_info" in keys(missing=missing)) is flagged


def test_thresholds_come_from_the_config() -> None:
    data = minimal_config()
    data["flags"] = {
        "large_group_passengers": 2,
        "last_minute_hours": 100,
        "long_distance_miles": 10,
    }
    config = validate_config(data, source="test")

    assert keys(config) == ["large_group", "last_minute", "long_distance"]


def test_each_flag_says_why() -> None:
    flags = evaluate_flags(
        replace(CALM, passengers=8, miles=Decimal(150), missing=["dropoff"]), CONFIG, NOW
    )

    assert [(flag.key, flag.reason) for flag in flags] == [
        ("large_group", "8 passengers (flagged at 6 or more)"),
        ("long_distance", "150 miles (flagged at 100 or more)"),
        ("missing_info", "cannot quote without: dropoff"),
    ]
