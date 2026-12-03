import logging
from datetime import UTC, datetime, timedelta, timezone

import pytest

from ridedesk.adapters.maps import MapsError, Route
from ridedesk.booking_form import FormError
from ridedesk.config.schema import BusinessConfig
from ridedesk.quoting import TripDetails, local_time, quote_trip
from tests.factories import minimal_config

NY = "America/New_York"


def test_a_naive_time_is_read_in_the_business_timezone() -> None:
    moment = local_time(datetime(2027, 1, 4, 12, 0), NY)

    assert moment.replace(tzinfo=None) == datetime(2027, 1, 4, 12, 0)
    assert moment.utcoffset() == timedelta(hours=-5)


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2027, 1, 5, 4, 30, tzinfo=UTC),
        datetime(2027, 1, 5, 6, 30, tzinfo=timezone(timedelta(hours=2))),
    ],
)
def test_a_time_with_an_offset_keeps_its_instant(moment: datetime) -> None:
    local = local_time(moment, NY)

    assert local == moment  # the same instant
    assert local.replace(tzinfo=None) == datetime(2027, 1, 4, 23, 30)  # 23:30 the evening before


def test_a_time_the_clocks_skip_is_rejected_on_pickup_at() -> None:
    # Spring forward: New York goes from 01:59 EST straight to 03:00 EDT.
    with pytest.raises(FormError) as raised:
        local_time(datetime(2027, 3, 14, 2, 30), NY)

    [(key, _message)] = raised.value.problems
    assert key == "pickup_at"


def test_a_time_the_clocks_repeat_is_the_first_one() -> None:
    # Fall back: 01:30 happens twice. fold=0 picks the first, still on EDT.
    moment = local_time(datetime(2027, 11, 7, 1, 30), NY)

    assert moment.utcoffset() == timedelta(hours=-4)
    assert moment.astimezone(UTC) == datetime(2027, 11, 7, 5, 30, tzinfo=UTC)


class FailingMaps:
    def __init__(self, status: int | None) -> None:
        self.status = status

    def distance(self, origin: str, destination: str) -> Route:
        raise MapsError("the maps service failed", status=self.status)


@pytest.mark.parametrize(
    ("status", "level"),
    [
        (401, logging.ERROR),  # a bad key: someone has to fix the configuration
        (403, logging.ERROR),
        (429, logging.ERROR),  # out of quota
        (500, logging.WARNING),
        (None, logging.WARNING),  # no route, or a timeout
    ],
)
def test_a_maps_failure_is_logged_by_how_urgent_it_is(
    status: int | None, level: int, caplog: pytest.LogCaptureFixture
) -> None:
    details = TripDetails(
        pickup_at=datetime(2027, 1, 4, 12, 0), vehicle_class="sedan", pickup="A", dropoff="B"
    )

    priced = quote_trip(
        details, BusinessConfig.model_validate(minimal_config()), FailingMaps(status), NY
    )

    assert priced.quote is None
    assert priced.missing == ["distance"]
    [record] = [r for r in caplog.records if r.name == "ridedesk.quoting"]
    assert record.levelno == level
    assert "the maps service failed" in record.getMessage()
