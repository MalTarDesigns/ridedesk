"""GoogleMaps against a fake transport: no network, no key needed."""

import json
import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from ridedesk.adapters import registry
from ridedesk.adapters.maps import ROUTES_URL, CachedMaps, GoogleMaps, MapsError, Route
from ridedesk.config.schema import BusinessConfig
from ridedesk.quoting import TripDetails, quote_trip
from tests.factories import minimal_config, suite_settings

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
    ("answer", "message", "status"),
    [
        (answer_json({"error": {"code": 403, "status": "PERMISSION_DENIED"}}, 403), "403", 403),
        (answer_json({"error": {"code": 429}}, 429), "429", 429),
        (answer_json({"error": {"code": 500}}, 500), "500", 500),
        (answer_json({"routes": [{"distanceMeters": "far"}]}), "could not read", None),
        (lambda _: httpx.Response(200, text="<html>"), "could not read", None),
    ],
)
def test_a_failed_or_unreadable_answer_is_a_maps_error(
    answer: Callable[[httpx.Request], httpx.Response], message: str, status: int | None
) -> None:
    with pytest.raises(MapsError, match=message) as caught:
        maps_answering(answer).distance("JFK", "Times Square")

    assert caught.value.status == status
    assert "test-key" not in str(caught.value)


def test_a_timeout_is_a_maps_error() -> None:
    def time_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(MapsError, match="did not answer in time") as caught:
        maps_answering(time_out).distance("JFK", "Times Square")

    assert caught.value.status is None


def test_the_client_has_a_short_connect_and_a_ten_second_timeout() -> None:
    timeout = GoogleMaps("test-key").client.timeout

    assert (timeout.connect, timeout.read, timeout.write, timeout.pool) == (3.0, 10.0, 10.0, 10.0)


def connect_time_out(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("slow", request=request)


@pytest.mark.parametrize(
    "answer", [answer_json({"error": {"code": 403}}, 403), answer_json({}, 500), connect_time_out]
)
def test_the_key_is_never_in_an_error_or_the_log(
    answer: Callable[[httpx.Request], httpx.Response], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    maps = maps_answering(answer)
    details = TripDetails(
        pickup_at=datetime(2027, 1, 4, 12, 0), vehicle_class="sedan", pickup="A", dropoff="B"
    )

    with pytest.raises(MapsError) as caught:
        maps.distance("A", "B")
    priced = quote_trip(
        details, BusinessConfig.model_validate(minimal_config()), maps, "America/New_York"
    )

    assert priced.missing == ["distance"]
    assert caplog.records  # the failure was logged
    assert "test-key" not in str(caught.value)
    assert "test-key" not in caplog.text


def test_a_blank_address_is_rejected_before_any_request() -> None:
    seen: list[httpx.Request] = []

    with pytest.raises(ValueError):
        maps_answering(answer_json(ONE_ROUTE), seen).distance("  ", "Times Square")
    assert seen == []


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_the_registry_needs_a_key(key: SecretStr | None) -> None:
    with pytest.raises(registry.ProviderNotConfiguredError, match="GOOGLE_MAPS_API_KEY"):
        registry.MAPS["google"](suite_settings(google_maps_api_key=key))


def test_the_registry_builds_google_maps_with_a_key() -> None:
    maps = registry.MAPS["google"](suite_settings(google_maps_api_key=SecretStr("k")))
    # Behind the route cache, so a form preview does not pay for every keystroke.
    assert isinstance(maps, CachedMaps)
    assert isinstance(maps.inner, GoogleMaps)
