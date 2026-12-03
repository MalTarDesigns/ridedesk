"""The route cache in front of the paid maps service."""

from decimal import Decimal

import pytest

from ridedesk.adapters.maps import CachedMaps, MapsError, Route


class CountingMaps:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = False

    def distance(self, origin: str, destination: str) -> Route:
        self.calls.append((origin, destination))
        if self.fail:
            raise MapsError("the maps service answered HTTP 503")
        return Route(miles=Decimal(len(self.calls)), minutes=10)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_the_same_trip_is_asked_once() -> None:
    inner = CountingMaps()
    maps = CachedMaps(inner, max_entries=512, ttl_seconds=3600)

    first = maps.distance("1 Main St", "JFK")
    second = maps.distance("  1 MAIN st ", "jfk ")  # trimmed and case-folded

    assert first == second
    assert inner.calls == [("1 Main St", "JFK")]


def test_direction_matters() -> None:
    inner = CountingMaps()
    maps = CachedMaps(inner, max_entries=512, ttl_seconds=3600)

    maps.distance("A", "B")
    maps.distance("B", "A")

    assert len(inner.calls) == 2


def test_an_entry_expires_after_the_ttl() -> None:
    inner, clock = CountingMaps(), Clock()
    maps = CachedMaps(inner, max_entries=512, ttl_seconds=3600, clock=clock)

    maps.distance("A", "B")
    clock.now = 3599
    maps.distance("A", "B")
    clock.now = 3601
    maps.distance("A", "B")

    assert len(inner.calls) == 2


def test_the_least_recently_used_entry_is_dropped_when_full() -> None:
    inner = CountingMaps()
    maps = CachedMaps(inner, max_entries=2, ttl_seconds=3600)

    maps.distance("A", "1")
    maps.distance("B", "1")
    maps.distance("A", "1")  # A is now the most recent
    maps.distance("C", "1")  # drops B
    maps.distance("A", "1")
    maps.distance("B", "1")

    assert [origin for origin, _ in inner.calls] == ["A", "B", "C", "B"]


def test_failures_are_not_cached() -> None:
    inner = CountingMaps()
    maps = CachedMaps(inner, max_entries=512, ttl_seconds=3600)
    inner.fail = True

    with pytest.raises(MapsError):
        maps.distance("A", "B")
    inner.fail = False
    maps.distance("A", "B")

    assert len(inner.calls) == 2


def test_a_blank_address_is_rejected_without_a_lookup() -> None:
    inner = CountingMaps()
    maps = CachedMaps(inner, max_entries=512, ttl_seconds=3600)

    with pytest.raises(ValueError):
        maps.distance(" ", "B")

    assert inner.calls == []
