"""What the owner's booking form needs: its config, a live preview, and phone bookings."""

import dataclasses
import logging
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ridedesk.adapters.messages import EmailMessage, SendResult
from ridedesk.api.v1.bookings import EMAIL_FAILED, SEND_FAILED
from ridedesk.auth import SESSION_COOKIE, create_owner
from ridedesk.availability import calendar_id, is_available
from ridedesk.main import create_app
from ridedesk.models import Business
from tests.api_helpers import OWNER_PASSWORD, TIMEZONE, Api, api_config, local_noon
from tests.factories import suite_settings
from tests.test_bookings_api import FIELDS, book

TRIP = {
    "pickup_at": FIELDS["pickup_at"],
    "pickup": "1 Main St",
    "vehicle_class": "sedan",
    "airport": "JFK",
}


def form_url(business: uuid.UUID) -> str:
    return f"/v1/businesses/{business}/booking-form"


def preview_url(business: uuid.UUID) -> str:
    return f"/v1/businesses/{business}/bookings/preview"


def phone_booking(api: Api, business: uuid.UUID, **extra: Any) -> Any:
    return api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": FIELDS, **extra},
    )


# The form config


def test_the_form_config_comes_from_the_business_config(api: Api) -> None:
    business = api.business(
        overrides={
            "form_fields": [
                {"key": "pickup_at", "label": "When", "type": "datetime", "required": True}
            ]
        }
    )
    api.log_in_as_owner(business)

    response = api.client.get(form_url(business))

    assert response.status_code == 200
    assert response.json() == {
        "currency": "USD",
        "fields": [
            {
                "key": "pickup_at",
                "label": "When",
                "type": "datetime",
                "required": True,
                "options": [],
            }
        ],
        "option_labels": {
            "vehicle_class": {v["key"]: v["label"] for v in api_config()["vehicle_classes"]},
            "trip_type": {t["key"]: t["label"] for t in api_config()["trip_types"]},
        },
    }


def test_the_form_config_lists_fields_in_order_with_their_options(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    fields = api.client.get(form_url(business)).json()["fields"]

    assert [field["key"] for field in fields][:3] == ["name", "email", "pickup"]
    vehicle = next(field for field in fields if field["key"] == "vehicle_class")
    assert vehicle["options"] == ["sedan", "suv"]


def test_the_form_config_labels_the_options_that_name_config_keys(api: Api) -> None:
    business = api.business(
        overrides={
            "vehicle_classes": [
                {"key": "sedan", "label": "Town car", "passengers": 3, "luggage": 3},
                {"key": "suv", "label": "SUV", "passengers": 6, "luggage": 6},
            ]
        }
    )
    api.log_in_as_owner(business)

    labels = api.client.get(form_url(business)).json()["option_labels"]

    # The dashboard shows "Town car" where the booking stores "sedan".
    assert labels["vehicle_class"] == {"sedan": "Town car", "suv": "SUV"}


@pytest.mark.parametrize("method_and_url", ["get_form", "post_preview"])
def test_the_form_routes_are_owner_only(api: Api, method_and_url: str) -> None:
    mine, theirs = api.business(), api.business()

    def call(business: uuid.UUID) -> Any:
        if method_and_url == "get_form":
            return api.client.get(form_url(business))
        return api.client.post(preview_url(business), json=TRIP)

    assert call(mine).status_code == 401
    api.log_in_as_owner(mine)
    # Another business's id is not found, so its existence is not confirmed.
    assert call(theirs).status_code == 404
    assert call(mine).status_code == 200


# The preview


def test_the_preview_shows_the_quote_and_that_the_time_is_free(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.post(preview_url(business), json=TRIP)

    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["quote"]["total"] == "144.00"  # JFK sedan flat rate plus 20% gratuity
    assert body["missing"] == []
    assert body["problem"] is None
    assert api.bookings(business) == []  # nothing saved


def test_the_preview_says_when_the_time_is_taken(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    start = datetime.fromisoformat(TRIP["pickup_at"]).replace(tzinfo=ZoneInfo(TIMEZONE))
    api.app.state.adapters.calendar.add_event(
        calendar_id(business), start + timedelta(minutes=30), start + timedelta(hours=2), "ride"
    )

    body = api.client.post(preview_url(business), json=TRIP).json()

    assert body["available"] is False
    assert body["quote"] is not None  # still priced, so he can decide


def test_the_preview_says_what_pricing_still_needs(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    body = api.client.post(
        preview_url(business), json={"pickup_at": TRIP["pickup_at"], "pickup": "1 Main St"}
    ).json()

    assert body["quote"] is None
    assert body["missing"] == ["vehicle_class", "dropoff"]
    assert body["problem"]
    assert body["available"] is True


def test_the_preview_rejects_a_time_that_does_not_parse(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.post(preview_url(business), json={"pickup_at": "Friday"})

    assert response.status_code == 422


# Phone bookings


def test_a_phone_booking_is_confirmed_without_an_approval_step(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = phone_booking(api, business)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "confirmed"
    assert body["approved_at"] is not None
    [saved] = api.bookings(business)
    assert saved.status == "confirmed"
    assert saved.approved_at is not None


def test_an_online_request_still_waits_for_the_owner(api: Api) -> None:
    business = api.business()

    body = book(api, business).json()

    assert body["status"] == "requested"
    [saved] = api.bookings(business)
    assert saved.approved_at is None
    assert saved.owner_price is None
    assert saved.send_confirmation is False


@pytest.mark.parametrize("choice", [True, False])
def test_the_owners_confirmation_choice_is_stored(api: Api, choice: bool) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    body = phone_booking(api, business, send_confirmation=choice).json()

    assert body["send_confirmation"] is choice
    [saved] = api.bookings(business)
    assert saved.send_confirmation is choice


def test_the_owners_price_wins_and_the_quote_is_kept(
    api: Api, caplog: pytest.LogCaptureFixture
) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    with caplog.at_level(logging.INFO, logger="ridedesk.api.v1.bookings"):
        body = phone_booking(api, business, price="160.00").json()

    assert body["owner_price"] == "160.00"
    assert body["quote"]["total"] == "144.00"
    [saved] = api.bookings(business)
    assert saved.owner_price == Decimal("160.00")
    assert saved.quote_total == Decimal("144.00")
    [record] = [r for r in caplog.records if r.message.startswith("owner price")]
    assert record.__dict__["booking_id"] == body["id"]
    assert record.__dict__["quoted"] == "144.00"
    assert record.__dict__["owner_price"] == "160.00"
    assert record.__dict__["difference"] == "16.00"


def test_an_owners_price_is_kept_when_the_trip_cannot_be_priced(
    api: Api, caplog: pytest.LogCaptureFixture
) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    fields = {**FIELDS, "airport": None}  # no drop-off and no airport, so no distance

    with caplog.at_level(logging.INFO, logger="ridedesk.api.v1.bookings"):
        response = api.client.post(
            f"/v1/businesses/{business}/bookings",
            json={"source": "phone", "fields": fields, "price": "99.50"},
        )

    assert response.status_code == 201
    assert response.json()["quote"] is None
    assert response.json()["owner_price"] == "99.50"
    [record] = [r for r in caplog.records if r.message.startswith("owner price")]
    assert record.__dict__["quoted"] is None
    assert record.__dict__["difference"] is None


@pytest.mark.parametrize("price", ["0", "-5", "12.345", "1000000", "ten"])
def test_an_owners_price_must_be_a_positive_amount_in_cents(api: Api, price: str) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = phone_booking(api, business, price=price)

    assert response.status_code == 422
    assert api.bookings(business) == []


@pytest.mark.parametrize("extra", [{"price": "100.00"}, {"send_confirmation": True}])
def test_a_customer_cannot_set_a_price_or_the_confirmation_choice(
    api: Api, extra: dict[str, Any]
) -> None:
    business = api.business()
    api.client.cookies.delete(SESSION_COOKIE)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings", json={"fields": FIELDS, **extra}
    )

    assert response.status_code == 422
    [problem] = response.json()["detail"]
    assert problem["loc"] == ["body", next(iter(extra))]
    assert api.bookings(business) == []


def test_a_phone_booking_in_the_past_is_still_refused(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": {**FIELDS, "pickup_at": local_noon(days_ahead=-2)}},
    )

    assert response.status_code == 422


@pytest.mark.parametrize(("source", "locked"), [("phone", True), ("online", False)])
def test_the_business_is_locked_from_the_calendar_check_to_the_save(
    api: Api, monkeypatch: pytest.MonkeyPatch, source: str, locked: bool
) -> None:
    # A confirmed (phone) booking holds the calendar, so another transaction
    # trying to lock the business while its check runs must fail, and two saves
    # for one slot cannot interleave. An online request holds nothing, so it
    # takes no lock and requests never queue behind each other.
    business = api.business()
    api.log_in_as_owner(business)
    seen: list[bool] = []

    def check_while_locked(*args: Any) -> bool:
        with api.engine.connect() as other:
            try:
                other.execute(
                    text("SELECT id FROM businesses WHERE id = :id FOR UPDATE NOWAIT"),
                    {"id": business},
                )
                seen.append(False)
            except OperationalError:
                seen.append(True)
        return is_available(*args)

    monkeypatch.setattr("ridedesk.api.v1.bookings.is_available", check_while_locked)

    assert book(api, business, source=source).status_code == 201
    assert seen == [locked]


# The confirmation the owner asks for


def test_a_chosen_confirmation_is_emailed_after_the_booking_is_saved(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = phone_booking(api, business, send_confirmation=True)

    assert response.status_code == 201
    assert response.json()["confirmation"] == {"sent": True, "problem": None}
    [email] = api.app.state.adapters.email.outbox
    assert email.to == FIELDS["email"]
    [message] = api.messages(business)
    assert (message.type, message.status) == ("confirmation", "sent")
    assert str(message.booking_id) == response.json()["id"]


def test_no_confirmation_goes_out_unless_the_owner_asks(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = phone_booking(api, business, send_confirmation=False)

    assert response.json()["confirmation"] is None
    assert api.app.state.adapters.email.outbox == []
    assert api.messages(business) == []


def test_a_confirmation_with_nowhere_to_go_does_not_fail_the_booking(api: Api) -> None:
    form = [
        {**field, "required": False} if field["key"] == "email" else field
        for field in api_config()["form_fields"]
    ]
    business = api.business(overrides={"form_fields": form})
    api.log_in_as_owner(business)
    fields = {key: value for key, value in FIELDS.items() if key != "email"}

    response = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": fields, "send_confirmation": True},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "confirmed"
    assert response.json()["confirmation"] == {
        "sent": False,
        "problem": "the booking has no customer email",
    }
    [saved] = api.bookings(business)
    assert saved.send_confirmation is True
    assert api.messages(business) == []


class DownEmail:
    def send(self, message: EmailMessage) -> SendResult:
        raise RuntimeError("provider unavailable")


def test_a_provider_failure_is_reported_and_the_booking_kept(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    api.app.state.adapters = dataclasses.replace(api.app.state.adapters, email=DownEmail())

    response = phone_booking(api, business, send_confirmation=True)

    assert response.status_code == 201
    # The dashboard gets a fixed line; the provider's own words stay in the message row.
    assert response.json()["confirmation"] == {"sent": False, "problem": EMAIL_FAILED}
    assert len(api.bookings(business)) == 1
    [message] = api.messages(business)
    assert message.status == "failed"
    assert message.error == "provider unavailable"


def test_an_unexpected_send_error_is_logged_without_customer_data_and_the_booking_kept(
    api: Api, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    def explode(*_: Any) -> None:
        raise RuntimeError(f"template blew up for {FIELDS['email']}")

    monkeypatch.setattr("ridedesk.api.v1.bookings.send_booking_confirmation", explode)

    with caplog.at_level(logging.ERROR, logger="ridedesk.api.v1.bookings"):
        response = phone_booking(api, business, send_confirmation=True)

    assert response.status_code == 201
    assert response.json()["confirmation"] == {"sent": False, "problem": SEND_FAILED}
    assert len(api.bookings(business)) == 1
    [record] = caplog.records
    assert record.__dict__["booking_id"] == response.json()["id"]
    logged = record.getMessage() + str(record.__dict__) + (caplog.text or "")
    assert FIELDS["email"] not in logged
    assert FIELDS["name"] not in logged


def test_a_phone_booking_holds_the_database_calendar(api: Api) -> None:
    # The real calendar: a confirmed phone booking makes an overlapping one a 409,
    # and the preview says the time is taken.
    settings = suite_settings(
        database_url=api.engine.url.render_as_string(hide_password=False),
        verticals_dir=api.verticals_dir,
        calendar_provider="database",
    )
    business = api.business()
    email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    with Session(api.engine) as session:
        create_owner(session, session.get_one(Business, business), email, OWNER_PASSWORD)
        session.commit()
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        login = client.post("/v1/auth/login", json={"email": email, "password": OWNER_PASSWORD})
        assert login.status_code == 204
        url = f"/v1/businesses/{business}/bookings"
        overlapping = {**FIELDS, "pickup_at": local_noon(minute=30)}

        first = client.post(url, json={"source": "phone", "fields": FIELDS})
        second = client.post(url, json={"source": "phone", "fields": overlapping})
        preview = client.post(
            preview_url(business), json={**TRIP, "pickup_at": local_noon(minute=30)}
        )

    assert first.status_code == 201
    assert second.status_code == 409
    assert preview.json()["available"] is False
    assert len(api.bookings(business)) == 1


def test_every_booking_response_carries_the_business_currency(api: Api) -> None:
    # The owner's price has no quote beside it to say its currency, so the booking does.
    business = api.business(overrides={"pricing": {"currency": "CAD"}})
    api.log_in_as_owner(business)
    fields = {**FIELDS, "airport": None}  # cannot be priced, so there is no quote currency

    created = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": fields, "price": "99.00"},
    ).json()
    listed = api.client.get(f"/v1/businesses/{business}/bookings").json()
    detail = api.client.get(f"/v1/businesses/{business}/bookings/{created['id']}").json()

    assert created["quote"] is None
    assert created["currency"] == listed[0]["currency"] == detail["currency"] == "CAD"
