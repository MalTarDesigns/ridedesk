"""The owner's dashboard routes: bookings list and detail, and phone bookings."""

import json
import uuid
from typing import Any

import pytest

from ridedesk.auth import SESSION_COOKIE
from tests.api_helpers import Api, local_noon
from tests.test_bookings_api import FIELDS, book


def without_confirmation(created: dict[str, Any]) -> dict[str, Any]:
    """A create response as list and detail return it: they have no confirmation outcome."""
    assert created["confirmation"] is None
    return {key: value for key, value in created.items() if key != "confirmation"}


def owner_routes(business_id: uuid.UUID) -> list[str]:
    return [
        "/v1/auth/me",
        f"/v1/businesses/{business_id}/bookings",
        f"/v1/businesses/{business_id}/bookings/{uuid.uuid4()}",
        f"/v1/businesses/{business_id}/bookings/{uuid.uuid4()}/messages",
    ]


@pytest.mark.parametrize("route_index", [0, 1, 2, 3])
def test_every_dashboard_route_rejects_a_request_that_is_not_logged_in(
    api: Api, route_index: int
) -> None:
    business = api.business()

    response = api.client.get(owner_routes(business)[route_index])

    assert response.status_code == 401
    assert response.json() == {"detail": "Not logged in"}


def test_the_list_returns_the_owners_bookings_by_pickup_time(api: Api) -> None:
    business = api.business()
    # Logged in first: the owner gets the whole booking back, customers a receipt.
    api.log_in_as_owner(business)
    later = book(api, business, pickup_at=local_noon(days_ahead=9)).json()
    sooner = book(api, business, pickup_at=local_noon(days_ahead=3)).json()

    response = api.client.get(f"/v1/businesses/{business}/bookings")

    assert response.status_code == 200
    assert [b["id"] for b in response.json()] == [sooner["id"], later["id"]]
    # The same shape the create endpoint returns, less its confirmation outcome.
    assert response.json()[0] == without_confirmation(sooner)


def test_the_list_filters_by_a_pickup_window(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    book(api, business, pickup_at=local_noon(days_ahead=3))
    inside = book(api, business, pickup_at=local_noon(days_ahead=6)).json()
    book(api, business, pickup_at=local_noon(days_ahead=9))

    response = api.client.get(
        f"/v1/businesses/{business}/bookings",
        params={
            "start": local_noon(days_ahead=5) + "-05:00",
            "end": local_noon(days_ahead=7) + "-05:00",
        },
    )

    assert [b["id"] for b in response.json()] == [inside["id"]]


def test_the_list_caps_the_number_of_rows(api: Api) -> None:
    business = api.business()
    for day in (3, 4, 5):
        book(api, business, pickup_at=local_noon(days_ahead=day))
    api.log_in_as_owner(business)

    response = api.client.get(f"/v1/businesses/{business}/bookings", params={"limit": 2})

    assert len(response.json()) == 2


def test_the_detail_returns_one_booking(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    created = book(api, business).json()

    response = api.client.get(f"/v1/businesses/{business}/bookings/{created['id']}")

    assert response.status_code == 200
    assert response.json() == without_confirmation(created)


def test_the_detail_of_an_unknown_booking_is_404(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.get(f"/v1/businesses/{business}/bookings/{uuid.uuid4()}")

    assert response.status_code == 404


def test_an_owner_cannot_read_another_business(api: Api) -> None:
    mine, theirs = api.business(), api.business()
    their_booking = api.requested_id(theirs, book(api, theirs))
    api.log_in_as_owner(mine)

    listing = api.client.get(f"/v1/businesses/{theirs}/bookings")
    detail = api.client.get(f"/v1/businesses/{theirs}/bookings/{their_booking}")
    # Asking for their booking under my own business id finds nothing either.
    crossed = api.client.get(f"/v1/businesses/{mine}/bookings/{their_booking}")

    # 404, not 403, so another tenant's ids are not confirmed to exist.
    assert listing.status_code == 404
    assert detail.status_code == 404
    assert crossed.status_code == 404


def test_a_phone_booking_needs_the_owner_to_be_logged_in(api: Api) -> None:
    business = api.business()

    response = book(api, business, source="phone")

    assert response.status_code == 401
    assert api.bookings(business) == []


def test_a_phone_booking_for_another_business_is_404(api: Api) -> None:
    mine, theirs = api.business(), api.business()
    api.log_in_as_owner(mine)

    response = book(api, theirs, source="phone")

    assert response.status_code == 404
    assert api.bookings(theirs) == []


def test_an_online_request_needs_no_login(api: Api) -> None:
    business = api.business()
    api.client.cookies.delete(SESSION_COOKIE)

    response: Any = book(api, business, source="online")

    assert response.status_code == 201


def test_the_list_rejects_a_window_without_a_timezone(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    naive = api.client.get(
        f"/v1/businesses/{business}/bookings", params={"start": "2026-12-01T00:00:00"}
    )
    aware = api.client.get(
        f"/v1/businesses/{business}/bookings", params={"start": "2026-12-01T00:00:00Z"}
    )

    assert naive.status_code == 422
    assert aware.status_code == 200


@pytest.mark.parametrize("content_type", [None, "text/plain"])
def test_a_phone_booking_must_be_sent_as_json(api: Api, content_type: str | None) -> None:
    # An HTML form on another site can send text/plain, but not JSON.
    business = api.business()
    api.log_in_as_owner(business)
    body = json.dumps({"source": "phone", "fields": FIELDS})
    headers = {"Content-Type": content_type} if content_type else {}

    response = api.client.post(f"/v1/businesses/{business}/bookings", content=body, headers=headers)

    assert response.status_code == 422
    assert api.bookings(business) == []


def test_a_phone_booking_from_another_site_is_refused(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": FIELDS},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert api.bookings(business) == []


def test_a_phone_booking_from_the_dashboard_origin_is_accepted(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": FIELDS},
        headers={"Origin": "https://testserver"},
    )

    assert response.status_code == 201


def test_an_online_booking_from_another_site_is_still_accepted(api: Api) -> None:
    # The booking widget (S-10) posts from the business's own website.
    business = api.business()

    response = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"fields": FIELDS},
        headers={"Origin": "https://some-car-service.example"},
    )

    assert response.status_code == 201
