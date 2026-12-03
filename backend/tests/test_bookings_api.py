import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from ridedesk.availability import calendar_id
from ridedesk.main import create_app
from ridedesk.models import Booking, BookingStatus
from tests.api_helpers import TIMEZONE, Api, api_config, local_noon
from tests.factories import suite_settings

FIELDS: dict[str, Any] = {
    "name": "Ada Lovelace",
    "email": "ada@example.com",
    "pickup": "1 Main St",
    "pickup_at": local_noon(),
    "passengers": 2,
    "vehicle_class": "sedan",
    "airport": "JFK",
}


def book(api: Api, business_id: uuid.UUID, source: str | None = None, **fields: Any) -> Any:
    body: dict[str, Any] = {"fields": {**FIELDS, **fields}}
    if source:
        body["source"] = source
    return api.client.post(f"/v1/businesses/{business_id}/bookings", json=body)


def test_a_valid_request_is_saved_as_requested(api: Api) -> None:
    business = api.business()

    response = book(api, business)

    assert response.status_code == 201
    body = response.json()
    # The customer gets a receipt; the rest is the owner's (see test_widget_cors).
    assert body == {
        "booking_number": body["booking_number"],
        "status": "requested",
        "estimate": {"currency": "USD", "total": "144.00"},
    }

    [saved] = api.bookings(business)  # check the row itself, not only the response
    assert saved.id.hex[:8].upper() == body["booking_number"]
    assert saved.flags == []
    assert saved.status == "requested"
    assert saved.source == "online"
    assert saved.quote_total == Decimal("144.00")
    assert saved.fields["name"] == "Ada Lovelace"
    assert saved.pickup_at == datetime.fromisoformat(FIELDS["pickup_at"]).replace(
        tzinfo=ZoneInfo(TIMEZONE)
    )
    assert saved.driver_id is None
    # No drop-off, so no route time: the ride holds the one hour minimum.
    assert saved.ride_ends_at == saved.pickup_at + timedelta(hours=1)


def test_source_and_response_timestamps_are_recorded(api: Api) -> None:
    business = api.business()
    before = datetime.now(UTC)

    response = book(api, business, source="online")

    [saved] = api.bookings(business)
    assert saved.source == "online"
    assert before - timedelta(seconds=5) <= saved.created_at <= datetime.now(UTC)
    # Set when the owner first acts and when he approves (S-8).
    assert saved.first_response_at is None
    assert saved.approved_at is None
    assert response.status_code == 201


def test_the_logged_in_owner_can_enter_a_phone_booking(api: Api) -> None:
    # Phone bookings are the owner's. Without his login it is 401, see test_dashboard_api.
    business = api.business()
    api.log_in_as_owner(business)

    response = book(api, business, source="phone")

    assert response.status_code == 201
    [saved] = api.bookings(business)
    assert saved.source == "phone"


def test_an_unknown_source_is_rejected(api: Api) -> None:
    business = api.business()

    assert book(api, business, source="email").status_code == 422
    assert api.bookings(business) == []


def test_fields_are_checked_against_the_configured_form(api: Api) -> None:
    business = api.business()

    response = book(api, business, email="nope", vehicle_class="limo", price=1, name="")

    assert response.status_code == 422
    problems = {tuple(item["loc"]): item["msg"] for item in response.json()["detail"]}
    assert problems == {
        ("body", "fields", "price"): "not a field on this form",
        ("body", "fields", "name"): "this field is required",
        ("body", "fields", "email"): "enter a valid email address",
        ("body", "fields", "vehicle_class"): "choose one of: sedan, suv",
    }
    assert api.bookings(business) == []


def test_the_form_comes_from_the_business_config(api: Api) -> None:
    # The owner made notes required, so a request without them is rejected.
    business = api.business(
        overrides={
            "form_fields": [
                *(f for f in api_config()["form_fields"] if f["key"] != "notes"),
                {"key": "notes", "label": "Notes", "type": "textarea", "required": True},
            ]
        }
    )

    response = book(api, business)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "fields", "notes"]


def test_a_pickup_in_the_past_is_rejected(api: Api) -> None:
    business = api.business()

    response = book(api, business, pickup_at=local_noon(days_ahead=-1))

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "fields", "pickup_at"]
    assert api.bookings(business) == []


def test_a_pickup_time_the_clocks_skip_is_rejected(api: Api) -> None:
    # 2030-03-10 02:30 never happens in New York: the clocks jump from 02:00 to 03:00.
    business = api.business()

    response = book(api, business, pickup_at="2030-03-10T02:30:00")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "fields", "pickup_at"]
    assert api.bookings(business) == []


def test_a_taken_time_is_refused_through_the_calendar(api: Api) -> None:
    business = api.business()
    start = datetime.fromisoformat(FIELDS["pickup_at"]).replace(tzinfo=ZoneInfo(TIMEZONE))
    api.app.state.adapters.calendar.add_event(
        calendar_id(business), start + timedelta(minutes=30), start + timedelta(hours=2), "ride"
    )

    response = book(api, business)

    assert response.status_code == 409
    assert api.bookings(business) == []
    # Another business is not affected by this one's calendar.
    assert book(api, api.business()).status_code == 201


def test_an_hourly_ride_holds_the_billed_hours(api: Api) -> None:
    # One hour booked, two billed (the minimum), so a 13:30 event clashes with a noon pickup.
    business = api.business()
    start = datetime.fromisoformat(FIELDS["pickup_at"]).replace(tzinfo=ZoneInfo(TIMEZONE))
    api.app.state.adapters.calendar.add_event(
        calendar_id(business), start + timedelta(minutes=90), start + timedelta(hours=3), "ride"
    )

    response = book(api, business, hours=1, airport=None)

    assert response.status_code == 409
    assert api.bookings(business) == []


def test_the_database_calendar_is_held_by_confirmed_bookings_only(api: Api) -> None:
    settings = suite_settings(
        database_url=api.engine.url.render_as_string(hide_password=False),
        verticals_dir=api.verticals_dir,
        calendar_provider="database",
    )
    business = api.business()
    with TestClient(create_app(settings)) as client:

        def book_noon() -> int:
            url = f"/v1/businesses/{business}/bookings"
            status: int = client.post(url, json={"fields": FIELDS}).status_code
            return status

        assert book_noon() == 201
        assert book_noon() == 201  # a request waiting for the owner holds nothing
        first = api.bookings(business)[0]
        with Session(api.engine) as session:
            session.execute(
                update(Booking).where(Booking.id == first.id).values(status=BookingStatus.CONFIRMED)
            )
            session.commit()

        assert book_noon() == 409  # the confirmed booking holds its hour
    assert len(api.bookings(business)) == 2


def test_rule_based_flags_are_stored_with_thresholds_from_config(api: Api) -> None:
    business = api.business(overrides={"flags": {"long_distance_miles": 1}})
    soon = datetime.now(ZoneInfo(TIMEZONE)) + timedelta(hours=2)

    response = book(
        api,
        business,
        passengers=8,
        airport=None,
        dropoff="500 Park Ave",
        pickup_at=soon.replace(tzinfo=None).isoformat(timespec="minutes"),
    )

    assert response.status_code == 201
    [saved] = api.bookings(business)
    keys = {flag["key"] for flag in saved.flags}
    assert {"large_group", "last_minute", "long_distance"} <= keys
    assert all(flag["reason"] for flag in saved.flags)


def test_an_after_hours_pickup_is_flagged(api: Api) -> None:
    business = api.business()

    book(api, business, pickup_at=local_noon(hour=23, minute=30))

    [saved] = api.bookings(business)
    assert [flag["key"] for flag in saved.flags] == ["after_hours"]


def test_a_pickup_time_with_an_offset_keeps_its_instant(api: Api) -> None:
    # 04:30 UTC is 23:30 (EST) or 00:30 (EDT) in New York: after hours either way.
    business = api.business()
    day = (datetime.now(UTC) + timedelta(days=30)).date()
    pickup_at = f"{day.isoformat()}T04:30:00Z"

    response = book(api, business, pickup_at=pickup_at)

    assert response.status_code == 201
    [saved] = api.bookings(business)
    assert saved.pickup_at == datetime.fromisoformat(pickup_at)
    assert [flag["key"] for flag in saved.flags] == ["after_hours"]
    assert saved.quote is not None
    assert "after_hours" in [line["rule"] for line in saved.quote["lines"]]


def test_a_pickup_time_with_an_offset_is_last_minute_by_its_instant(api: Api) -> None:
    business = api.business()
    soon = (datetime.now(UTC) + timedelta(hours=2)).replace(second=0, microsecond=0)

    response = book(api, business, pickup_at=soon.isoformat())

    assert response.status_code == 201
    [saved] = api.bookings(business)
    assert saved.pickup_at == soon
    assert "last_minute" in {flag["key"] for flag in saved.flags}


def test_a_request_that_cannot_be_priced_is_saved_with_missing_info(api: Api) -> None:
    business = api.business()

    response = book(api, business, airport=None)

    assert response.status_code == 201
    [saved] = api.bookings(business)
    assert saved.quote is None
    assert saved.quote_total is None
    assert saved.flags == [{"key": "missing_info", "reason": "cannot quote without: dropoff"}]


def test_a_request_without_a_route_is_saved_with_missing_info(api: Api) -> None:
    api.without_routes()
    business = api.business()

    response = book(api, business, airport=None, dropoff="500 Park Ave")

    assert response.status_code == 201
    [saved] = api.bookings(business)
    assert saved.quote is None
    assert saved.flags == [{"key": "missing_info", "reason": "cannot quote without: distance"}]
    assert saved.ride_ends_at == saved.pickup_at + timedelta(hours=1)


def test_an_unknown_business_is_404(api: Api) -> None:
    assert book(api, uuid.uuid4()).status_code == 404


def test_the_openapi_document_lists_both_endpoints_with_schemas(api: Api) -> None:
    assert api.client.get("/v1/docs").status_code == 200
    document = api.client.get("/v1/openapi.json").json()

    def schema_ref(operation: dict[str, Any], code: str) -> str:
        return str(operation["responses"][code]["content"]["application/json"]["schema"]["$ref"])

    quotes = document["paths"]["/v1/businesses/{business_id}/quotes"]["post"]
    bookings = document["paths"]["/v1/businesses/{business_id}/bookings"]["post"]
    assert quotes["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/TripDetails"
    )
    assert schema_ref(quotes, "200").endswith("/QuoteOut")
    assert bookings["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/BookingCreate"
    )
    # The owner gets the whole booking, a customer only a receipt.
    created = bookings["responses"]["201"]["content"]["application/json"]["schema"]
    assert sorted(ref["$ref"].rsplit("/", 1)[1] for ref in created["anyOf"]) == [
        "BookingCreated",
        "BookingReceipt",
    ]
    assert {"404", "409", "422"} <= bookings["responses"].keys()


def test_a_booking_whose_total_is_too_large_to_store_is_saved_unpriced(api: Api) -> None:
    from tests.test_quotes_api import FarMaps

    business = api.business(overrides={"pricing": {"per_mile": "99999.99"}})
    api.app.state.adapters = replace(api.app.state.adapters, maps=FarMaps())

    fields = {**FIELDS, "dropoff": "Somewhere far"}
    del fields["airport"]  # a distance trip, not the airport flat rate
    response = api.client.post(f"/v1/businesses/{business}/bookings", json={"fields": fields})

    assert response.status_code == 201, response.text
    assert response.json()["estimate"] is None
    [saved] = api.bookings(business)
    assert saved.quote is None
    assert saved.quote_total is None
    assert "missing_info" in [flag["key"] for flag in saved.flags]
