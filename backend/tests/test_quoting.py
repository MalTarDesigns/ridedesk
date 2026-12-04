from datetime import UTC, datetime, timedelta, timezone

import pytest

from ridedesk.booking_form import FormError
from ridedesk.quoting import local_time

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
