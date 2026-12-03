"""GoogleMaps against a fake transport: no network, no key needed."""

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from ridedesk.adapters import registry
from ridedesk.adapters.maps import ROUTES_URL, GoogleMaps, MapsError, Route
from ridedesk.settings import Settings

ONE_ROUTE = {"routes": [{"distanceMeters": 16093, "duration": "1530s"}]}


def maps_answering(
    answer: Callable[[httpx.Request], httpx.Response], seen: list[httpx.Request] | None = None
) -> GoogleMaps:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return answer(request)

    return GoogleMaps("test-key", httpx.Client(transport=httpx.MockTransport(handler)))


def answer_json(body: Any, status: int = 200) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _: httpx.Response(status, json=body)


def test_it_asks_compute_routes_for_driving_distance_and_time_only() -> None:
    seen: list[httpx.Request] = []

    maps_answering(answer_json(ONE_ROUTE), seen).distance(" JFK Airport ", "Times Square")

    [request] = seen
    assert request.method == "POST"
    assert str(request.url) == ROUTES_URL
    assert request.headers["X-Goog-Api-Key"] == "test-key"
    assert request.headers["X-Goog-FieldMask"] == "routes.distanceMeters,routes.duration"
    assert json.loads(request.content) == {
        "origin": {"address": "JFK Airport"},
        "destination": {"address": "Times Square"},
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_UNAWARE",
    }


def test_meters_and_seconds_become_miles_and_whole_minutes() -> None:
    route = maps_answering(answer_json(ONE_ROUTE)).distance("JFK", "Times Square")

    # 16093 m is 9.9997 miles; 1530 s is 25.5 minutes, rounded up.
    assert route == Route(miles=Decimal("10.0"), minutes=26)


def test_the_first_of_several_routes_is_used() -> None:
    body = {"routes": [{"distanceMeters": 1609, "duration": "60s"}, ONE_ROUTE["routes"][0]]}

    assert maps_answering(answer_json(body)).distance("A", "B").miles == Decimal("1.0")


def test_no_route_is_a_clear_error() -> None:
    with pytest.raises(MapsError, match="no driving route"):
        maps_answering(answer_json({})).distance("Honolulu", "Boston")


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (answer_json({"error": {"code": 403, "status": "PERMISSION_DENIED"}}, 403), "403"),
        (answer_json({"error": {"code": 500}}, 500), "500"),
        (answer_json({"routes": [{"distanceMeters": "far"}]}), "could not read"),
        (lambda _: httpx.Response(200, text="<html>"), "could not read"),
    ],
)
def test_a_failed_or_unreadable_answer_is_a_maps_error(
    answer: Callable[[httpx.Request], httpx.Response], message: str
) -> None:
    with pytest.raises(MapsError, match=message) as caught:
        maps_answering(answer).distance("JFK", "Times Square")

    assert "test-key" not in str(caught.value)


def test_a_timeout_is_a_maps_error() -> None:
    def time_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(MapsError, match="did not answer in time"):
        maps_answering(time_out).distance("JFK", "Times Square")


def test_the_client_has_a_timeout() -> None:
    timeout = GoogleMaps("test-key").client.timeout

    assert timeout.read is not None
    assert timeout.read <= 10


def test_a_blank_address_is_rejected_before_any_request() -> None:
    seen: list[httpx.Request] = []

    with pytest.raises(ValueError):
        maps_answering(answer_json(ONE_ROUTE), seen).distance("  ", "Times Square")
    assert seen == []


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_the_registry_needs_a_key(key: SecretStr | None) -> None:
    with pytest.raises(registry.ProviderNotConfiguredError, match="GOOGLE_MAPS_API_KEY"):
        registry.MAPS["google"](Settings(google_maps_api_key=key))


def test_the_registry_builds_google_maps_with_a_key() -> None:
    maps = registry.MAPS["google"](Settings(google_maps_api_key=SecretStr("k")))
    assert isinstance(maps, GoogleMaps)
