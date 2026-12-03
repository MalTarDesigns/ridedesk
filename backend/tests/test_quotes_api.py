import uuid
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from ridedesk.adapters.maps import MockMaps, Route
from ridedesk.pricing import cents
from tests.api_helpers import Api, local_noon

PICKUP = "1 Main St"
DROPOFF = "500 Park Ave"


def quote(api: Api, business_id: uuid.UUID, **details: Any) -> Any:
    body = {"vehicle_class": "sedan", "pickup": PICKUP, "pickup_at": local_noon(), **details}
    return api.client.post(f"/v1/businesses/{business_id}/quotes", json=body)


def rules(response: Any) -> list[str]:
    return [line["rule"] for line in response.json()["lines"]]


def test_a_distance_quote_uses_the_maps_adapter(api: Api) -> None:
    business = api.business()
    miles = MockMaps().distance(PICKUP, DROPOFF).miles

    response = quote(api, business, dropoff=DROPOFF)

    assert response.status_code == 200
    body = response.json()
    assert rules(response) == ["base_fare", "per_mile", "gratuity"]
    assert Decimal(body["miles"]) == miles
    fare = Decimal("50.00") + cents(Decimal("3.00") * miles)
    assert Decimal(body["total"]) == fare + cents(fare * Decimal("0.20"))
    assert body["currency"] == "USD"


def test_an_hourly_quote_charges_the_minimum(api: Api) -> None:
    response = quote(api, api.business(), hours="1")

    assert rules(response) == ["hourly", "gratuity"]
    assert response.json()["total"] == "180.00"  # 2 hour minimum at 75, plus 20%


def test_an_airport_quote_uses_the_flat_rate(api: Api) -> None:
    response = quote(api, api.business(), airport="JFK")

    assert rules(response) == ["airport_flat_rate", "gratuity"]
    assert response.json()["total"] == "144.00"


def test_a_late_pickup_adds_the_after_hours_surcharge(api: Api) -> None:
    response = quote(api, api.business(), airport="JFK", pickup_at=local_noon(hour=23))

    assert rules(response) == ["airport_flat_rate", "after_hours", "gratuity"]
    assert response.json()["total"] == "162.00"  # 120 + 15% (18) + 20% of 120 (24)


def test_prices_come_from_the_business_overrides(api: Api) -> None:
    business = api.business(overrides={"pricing": {"gratuity_percent": "0"}})

    response = quote(api, business, airport="JFK")

    assert response.json()["total"] == "120.00"


def test_a_trip_that_cannot_be_priced_names_what_is_missing(api: Api) -> None:
    response = quote(api, api.business())

    assert response.status_code == 422
    assert response.json()["detail"] == [
        {
            "loc": ["body", "dropoff"],
            "msg": "not enough to price this trip: dropoff",
            "type": "value_error",
        }
    ]


def test_without_a_route_a_distance_trip_names_the_distance(api: Api) -> None:
    api.without_routes()

    response = quote(api, api.business(), dropoff=DROPOFF)

    assert response.status_code == 422
    assert response.json()["detail"] == [
        {
            "loc": ["body", "distance"],
            "msg": "We could not work out the distance. You can still send your request.",
            "type": "value_error",
        }
    ]
    # What went wrong upstream is for the log, not the customer.
    assert "HTTP" not in response.text
    assert "403" not in response.text
    assert "maps service" not in response.text


def test_without_a_route_an_hourly_trip_is_still_quoted(api: Api) -> None:
    api.without_routes()

    response = quote(api, api.business(), dropoff=DROPOFF, hours="3")

    assert response.status_code == 200
    assert rules(response) == ["hourly", "gratuity"]
    assert response.json()["miles"] is None


def test_an_unknown_vehicle_class_is_rejected(api: Api) -> None:
    response = quote(api, api.business(), vehicle_class="limo", dropoff=DROPOFF)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "vehicle_class"]


def test_an_unknown_business_is_404(api: Api) -> None:
    assert quote(api, uuid.uuid4(), dropoff=DROPOFF).status_code == 404


def test_the_car_service_vertical_quotes_end_to_end(api: Api) -> None:
    # Smoke test on the real (placeholder) vertical file: shape only, since
    # its prices change when the business sends real ones.
    response = quote(api, api.business(vertical="car_service"), dropoff=DROPOFF)

    assert response.status_code == 200
    assert Decimal(response.json()["total"]) > 0


def test_a_pickup_time_the_clocks_skip_is_rejected(api: Api) -> None:
    # 2030-03-10 02:30 never happens in New York: the clocks jump from 02:00 to 03:00.
    response = quote(api, api.business(), dropoff=DROPOFF, pickup_at="2030-03-10T02:30:00")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "pickup_at"]


def test_a_drop_off_without_a_pickup_names_the_pickup(api: Api) -> None:
    response = quote(api, api.business(), pickup=None, dropoff=DROPOFF)

    assert response.status_code == 422
    assert [item["loc"] for item in response.json()["detail"]] == [["body", "pickup"]]


@pytest.mark.parametrize("key", ["vehicle_class", "airport"])
def test_text_inputs_are_bounded(api: Api, key: str) -> None:
    response = quote(api, api.business(), dropoff=DROPOFF, **{key: "x" * 2001})

    assert response.status_code == 422
    [problem] = response.json()["detail"]
    assert problem["loc"] == ["body", key]
    assert problem["type"] == "string_too_long"


def test_text_inputs_are_trimmed(api: Api) -> None:
    response = quote(api, api.business(), vehicle_class=" sedan ", airport=" JFK ")

    assert response.status_code == 200
    assert response.json()["total"] == "144.00"


class FarMaps:
    """A maps provider with an absurd distance, as a bad geocode might give."""

    def distance(self, origin: str, destination: str) -> Route:
        return Route(miles=Decimal("9999999"), minutes=60)


def test_a_total_too_large_to_store_is_unpriceable_not_a_crash(api: Api) -> None:
    # 9,999,999 miles at $99,999.99 a mile would not fit the bookings' money column.
    business = api.business(overrides={"pricing": {"per_mile": "99999.99"}})
    api.app.state.adapters = replace(api.app.state.adapters, maps=FarMaps())

    response = quote(api, business, dropoff=DROPOFF)

    assert response.status_code == 422
    assert response.json()["detail"] == [
        {
            "loc": ["body", "total"],
            "msg": "We could not price this trip. You can still send your request.",
            "type": "value_error",
        }
    ]
