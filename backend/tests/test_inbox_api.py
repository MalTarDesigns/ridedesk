"""The owner's inbox: approve, edit then approve, and decline online requests."""

import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.calendar import MockCalendar
from ridedesk.availability import calendar_id, hold_and_commit
from ridedesk.config.loader import resolve_config
from ridedesk.inbox import SlotTakenError, approve, booking_for_update
from ridedesk.main import create_app
from ridedesk.models import Booking, Business, Message
from tests.api_helpers import TIMEZONE, Api, api_config, local_noon
from tests.factories import suite_settings
from tests.test_bookings_api import FIELDS, book


def request_booking(api: Api, business: uuid.UUID, **fields: Any) -> str:
    """A customer's online request; returns its id."""
    response = book(api, business, **fields)
    assert response.status_code == 201, response.text
    booking_id: str = response.json()["id"]
    return booking_id


def act(api: Api, business: uuid.UUID, booking_id: str, action: str, body: Any = None) -> Any:
    return api.client.post(f"/v1/businesses/{business}/bookings/{booking_id}/{action}", json=body)


def saved(api: Api, business: uuid.UUID) -> Booking:
    [booking] = api.bookings(business)
    return booking


def pickup(day_offset: int = 30, hour: int = 12) -> datetime:
    return datetime.fromisoformat(local_noon(day_offset, hour)).replace(tzinfo=ZoneInfo(TIMEZONE))


def is_free(api: Api, business: uuid.UUID, start: datetime, hours: int = 1) -> bool:
    calendar = api.app.state.adapters.calendar
    return bool(calendar.is_free(calendar_id(business), start, start + timedelta(hours=hours)))


# Approve


def test_approving_confirms_the_booking_and_records_the_response_time(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)
    before = datetime.now(UTC)

    response = act(api, business, booking_id, "approve")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"
    booking = saved(api, business)
    assert booking.status == "confirmed"
    assert booking.approved_at is not None
    assert before <= booking.approved_at <= datetime.now(UTC)
    assert booking.first_response_at == booking.approved_at


def test_approving_keeps_the_quote_and_flags_the_customer_saw(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business, passengers=8)
    before = saved(api, business)
    api.log_in_as_owner(business)

    act(api, business, booking_id, "approve")

    after = saved(api, business)
    assert after.quote == before.quote
    assert after.quote_total == before.quote_total == Decimal("144.00")
    assert after.flags == before.flags
    assert after.fields == before.fields


def test_approving_holds_the_calendar(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    # A request does not hold the calendar (S-3).
    assert is_free(api, business, pickup())
    api.log_in_as_owner(business)

    act(api, business, booking_id, "approve")

    assert not is_free(api, business, pickup())
    assert saved(api, business).calendar_event_id is not None


def test_approving_a_time_taken_since_the_request_is_refused(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.app.state.adapters.calendar.add_event(
        calendar_id(business), pickup(), pickup() + timedelta(hours=1), "another ride"
    )
    api.log_in_as_owner(business)

    response = act(api, business, booking_id, "approve")

    assert response.status_code == 409
    assert response.json() == {"detail": "That time is no longer available"}
    booking = saved(api, business)
    assert booking.status == "requested"
    assert booking.approved_at is None
    assert booking.first_response_at is None


def test_two_requests_for_one_slot_cannot_both_be_approved(api: Api) -> None:
    business = api.business()
    first = request_booking(api, business)
    second = request_booking(api, business, name="Grace Hopper")
    api.log_in_as_owner(business)

    assert act(api, business, first, "approve").status_code == 200
    assert act(api, business, second, "approve").status_code == 409


@pytest.mark.parametrize("first", ["approve", "decline"])
@pytest.mark.parametrize("second", ["approve", "decline"])
def test_only_a_requested_booking_can_be_acted_on(api: Api, first: str, second: str) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)
    act(api, business, booking_id, first)
    before = saved(api, business)

    response = act(api, business, booking_id, second)

    assert response.status_code == 409
    assert response.json()["detail"] == f"This booking is already {before.status}"
    after = saved(api, business)
    assert (after.status, after.approved_at, after.first_response_at) == (
        before.status,
        before.approved_at,
        before.first_response_at,
    )


def test_a_request_whose_pickup_has_passed_cannot_be_approved(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    with api.engine.begin() as conn:
        conn.execute(
            Booking.__table__.update()  # type: ignore[attr-defined]
            .where(Booking.id == uuid.UUID(booking_id))
            .values(fields={**FIELDS, "pickup_at": local_noon(days_ahead=-1)})
        )
    api.log_in_as_owner(business)

    response = act(api, business, booking_id, "approve")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "fields", "pickup_at"]
    assert saved(api, business).status == "requested"


# Edit, then approve


def test_edits_are_checked_repriced_and_reflagged_before_approval(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)

    response = act(
        api,
        business,
        booking_id,
        "approve",
        {"fields": {**FIELDS, "vehicle_class": "suv", "airport": None, "passengers": 8}},
    )

    assert response.status_code == 200, response.text
    booking = saved(api, business)
    assert booking.status == "confirmed"
    assert booking.fields["vehicle_class"] == "suv"
    # No airport now, and no drop-off, so the trip cannot be priced.
    assert booking.quote is None
    assert {flag["key"] for flag in booking.flags} == {"large_group", "missing_info"}
    assert response.json()["flags"] == booking.flags


def test_an_edited_pickup_time_moves_the_booking_and_its_calendar_hold(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)

    act(api, business, booking_id, "approve", {"fields": {**FIELDS, "pickup_at": local_noon(31)}})

    booking = saved(api, business)
    assert booking.pickup_at == pickup(31)
    assert is_free(api, business, pickup(30))
    assert not is_free(api, business, pickup(31))


def test_an_edit_that_does_not_fit_the_form_changes_nothing(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    before = saved(api, business)
    api.log_in_as_owner(business)

    response = act(
        api, business, booking_id, "approve", {"fields": {**FIELDS, "passengers": "many"}}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "fields", "passengers"]
    after = saved(api, business)
    assert (after.status, after.fields, after.first_response_at) == (
        "requested",
        before.fields,
        None,
    )
    assert is_free(api, business, pickup())


def test_an_edit_to_a_taken_time_is_refused(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.app.state.adapters.calendar.add_event(
        calendar_id(business), pickup(31), pickup(31) + timedelta(hours=1), "another ride"
    )
    api.log_in_as_owner(business)

    response = act(
        api, business, booking_id, "approve", {"fields": {**FIELDS, "pickup_at": local_noon(31)}}
    )

    assert response.status_code == 409
    assert saved(api, business).fields["pickup_at"] == FIELDS["pickup_at"]


# Decline


def test_declining_records_the_response_time_and_holds_nothing(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)
    before = datetime.now(UTC)

    response = act(api, business, booking_id, "decline")

    assert response.status_code == 200
    assert response.json()["status"] == "declined"
    booking = saved(api, business)
    assert booking.status == "declined"
    assert booking.first_response_at is not None
    assert before <= booking.first_response_at <= datetime.now(UTC)
    assert booking.approved_at is None
    assert booking.calendar_event_id is None
    assert is_free(api, business, pickup())


# Access


@pytest.mark.parametrize("action", ["approve", "decline"])
def test_actions_need_the_owner(api: Api, action: str) -> None:
    business = api.business()
    booking_id = request_booking(api, business)

    response = act(api, business, booking_id, action)

    assert response.status_code == 401
    assert saved(api, business).status == "requested"


@pytest.mark.parametrize("action", ["approve", "decline"])
def test_another_business_cannot_act_on_a_request(api: Api, action: str) -> None:
    business, other = api.business(), api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(other)

    # Through its own business id, and through the request's.
    assert act(api, other, booking_id, action).status_code == 404
    assert act(api, business, booking_id, action).status_code == 404
    assert saved(api, business).status == "requested"


def test_an_unknown_booking_is_404(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    assert act(api, business, str(uuid.uuid4()), "approve").status_code == 404


# The inbox


def inbox(api: Api, business: uuid.UUID) -> Any:
    response = api.client.get(f"/v1/businesses/{business}/inbox")
    assert response.status_code == 200, response.text
    return response.json()


def test_the_inbox_lists_requests_soonest_pickup_first(api: Api) -> None:
    business = api.business()
    later = request_booking(api, business, pickup_at=local_noon(9))
    sooner = request_booking(api, business, pickup_at=local_noon(3), passengers=8)
    handled = request_booking(api, business, pickup_at=local_noon(5))
    api.log_in_as_owner(business)
    act(api, business, handled, "decline")

    items = inbox(api, business)

    assert [item["id"] for item in items] == [sooner, later]
    assert items[0]["status"] == "requested"
    assert items[0]["flags"][0]["key"] == "large_group"
    assert items[0]["flags"][0]["reason"]
    assert items[0]["quote"]["total"] == "144.00"
    assert items[0]["ai_suggestion"] is None


def test_the_inbox_preview_is_the_confirmation_approval_sends(api: Api) -> None:
    business = api.business(
        overrides={
            "templates": {
                "confirmation": {
                    "subject": "Your ride {booking_number} is confirmed",
                    "body": "Hi {name}, your {vehicle_label} from {pickup} is booked with "
                    "{business_name}. Total: {quote_total}.",
                }
            }
        }
    )
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)

    [item] = inbox(api, business)
    act(api, business, booking_id, "approve")

    assert item["confirmation"]["body"] == (
        "Hi Ada Lovelace, your Sedan from 1 Main St is booked with Test Rides. Total: USD 144.00."
    )
    [sent] = api.client.get(f"/v1/businesses/{business}/bookings/{booking_id}/messages").json()
    assert (sent["subject"], sent["body"]) == (
        item["confirmation"]["subject"],
        item["confirmation"]["body"],
    )


def test_the_inbox_has_no_preview_without_a_confirmation_template(api: Api) -> None:
    config = api_config()
    config["templates"] = {"reminder": {"subject": "Tomorrow", "body": "See you."}}
    (api.verticals_dir / "no_confirmation.yaml").write_text(yaml.safe_dump(config))
    business = api.business(vertical="no_confirmation")
    request_booking(api, business)
    api.log_in_as_owner(business)

    [item] = inbox(api, business)

    assert item["confirmation"] is None


def test_the_inbox_is_the_owners_only(api: Api) -> None:
    business, other = api.business(), api.business()
    request_booking(api, business)

    assert api.client.get(f"/v1/businesses/{business}/inbox").status_code == 401
    api.log_in_as_owner(other)
    assert api.client.get(f"/v1/businesses/{business}/inbox").status_code == 404
    assert inbox(api, other) == []


def test_concurrent_approvals_for_one_slot_cannot_both_confirm(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two requests for the same time, approved at the same moment from two phones.
    business = api.business()
    first = request_booking(api, business)
    second = request_booking(api, business, name="Grace Hopper")
    calendar = api.app.state.adapters.calendar
    real_is_free = calendar.is_free

    def slow_is_free(*args: Any) -> bool:
        free = bool(real_is_free(*args))
        time.sleep(0.3)  # wide enough for the other approval to check too, without the lock
        return free

    monkeypatch.setattr(calendar, "is_free", slow_is_free)
    with Session(api.engine) as session:
        config = resolve_config(session, session.get_one(Business, business), api.verticals_dir)

    def approve_in_own_session(booking_id: str) -> str:
        with Session(api.engine) as session:
            booking = booking_for_update(session, business, uuid.UUID(booking_id))
            assert booking is not None
            try:
                approve(
                    session, booking, config, api.app.state.adapters, TIMEZONE, datetime.now(UTC)
                )
            except SlotTakenError:
                return "refused"
            return "confirmed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(approve_in_own_session, [first, second]))

    assert results == ["confirmed", "refused"]
    statuses = sorted(booking.status for booking in api.bookings(business))
    assert statuses == ["confirmed", "requested"]


# The confirmation sent on approval


def test_a_confirmation_that_fails_to_send_does_not_undo_the_approval(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)

    def refuse(message: Any) -> Any:
        raise RuntimeError("provider down")

    monkeypatch.setattr(api.app.state.adapters.email, "send", refuse)
    response = act(api, business, booking_id, "approve")

    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"
    assert response.json()["confirmation"] == {
        "sent": False,
        "problem": "the email service did not accept it",
    }
    assert saved(api, business).status == "confirmed"


def test_a_request_without_an_email_is_approved_and_says_why_nothing_went(api: Api) -> None:
    form = api_config()["form_fields"]
    for field in form:
        if field["key"] == "email":
            field["required"] = False
    business = api.business(overrides={"form_fields": form})
    booking_id = request_booking(api, business, email=None)
    api.log_in_as_owner(business)

    response = act(api, business, booking_id, "approve")

    assert response.json()["status"] == "confirmed"
    assert response.json()["confirmation"] == {
        "sent": False,
        "problem": "the booking has no customer email",
    }


def test_a_confirmation_is_never_sent_twice(api: Api) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    with Session(api.engine) as session:
        session.add(
            Message(
                business_id=business,
                booking_id=uuid.UUID(booking_id),
                channel="email",
                recipient=FIELDS["email"],
                recipient_kind="customer",
                type="confirmation",
                body="sent before",
                status="sent",
            )
        )
        session.commit()
    api.log_in_as_owner(business)

    response = act(api, business, booking_id, "approve")

    assert response.json()["status"] == "confirmed"
    assert response.json()["confirmation"] == {
        "sent": False,
        "problem": "a confirmation for this booking was already sent",
    }
    assert api.app.state.adapters.email.outbox == []


# The hold, with the database calendar (the production default)


@pytest.fixture
def db_api(api: Api) -> Iterator[Api]:
    """The same database and verticals, served by an app on the database calendar."""
    settings = suite_settings(
        database_url=api.engine.url.render_as_string(hide_password=False),
        verticals_dir=api.verticals_dir,
        calendar_provider="database",
    )
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        app = client.app
        assert isinstance(app, FastAPI)
        yield Api(client, app, api.engine, api.verticals_dir)


def test_an_edited_pickup_moves_the_hold_in_the_database_calendar(db_api: Api) -> None:
    business = db_api.business()
    booking_id = request_booking(db_api, business)
    db_api.log_in_as_owner(business)

    response = act(
        db_api, business, booking_id, "approve", {"fields": {**FIELDS, "pickup_at": local_noon(31)}}
    )

    assert response.status_code == 200, response.text
    booking = saved(db_api, business)
    assert booking.pickup_at == pickup(31)
    assert booking.ride_ends_at == pickup(31) + timedelta(hours=1)
    assert booking.calendar_event_id is None  # the booking row is the hold
    assert not is_free(db_api, business, pickup(31))
    assert is_free(db_api, business, pickup(30))


def test_a_request_saved_during_a_maps_outage_gets_its_real_window_on_approval(
    db_api: Api,
) -> None:
    # Find two addresses the mock maps puts more than an hour apart.
    maps = db_api.app.state.adapters.maps
    dropoff = next(
        f"{n} Far Rd"
        for n in range(1, 500)
        if maps.distance("1 Main St", f"{n} Far Rd").minutes > 60
    )
    minutes = maps.distance("1 Main St", dropoff).minutes
    business = db_api.business()
    db_api.without_routes()
    booking_id = request_booking(db_api, business, airport=None, dropoff=dropoff)
    saved_during_outage = saved(db_api, business)
    assert saved_during_outage.ride_ends_at - saved_during_outage.pickup_at == timedelta(hours=1)
    db_api.app.state.adapters = replace(db_api.app.state.adapters, maps=maps)  # maps is back
    db_api.log_in_as_owner(business)

    assert act(db_api, business, booking_id, "approve").status_code == 200

    booking = saved(db_api, business)
    assert booking.ride_ends_at - booking.pickup_at == timedelta(minutes=minutes)
    assert not is_free(db_api, business, pickup() + timedelta(minutes=minutes - 5))


def test_a_phone_booking_holds_the_calendar_against_a_later_approval(api: Api) -> None:
    business = api.business()
    request = request_booking(api, business)
    api.log_in_as_owner(business)
    # A request holds nothing, so the owner can still book the slot by phone.
    assert book(api, business, source="phone", name="Grace Hopper").status_code == 201

    response = act(api, business, request, "approve")

    assert response.status_code == 409
    assert response.json() == {"detail": "That time is no longer available"}


class FailingCommit:
    """Enough of a session for the hold helper, with a commit that fails."""

    def flush(self) -> None: ...

    def commit(self) -> None:
        raise RuntimeError("database went away")


def test_a_hold_is_taken_back_when_the_commit_fails() -> None:
    calendar = MockCalendar()
    booking = Booking(id=uuid.uuid4(), business_id=uuid.uuid4())
    window = (pickup(), pickup() + timedelta(hours=1))

    with pytest.raises(RuntimeError):
        hold_and_commit(FailingCommit(), calendar, booking, window)  # type: ignore[arg-type]

    assert calendar.is_free(calendar_id(booking.business_id), *window)


def test_two_taps_on_one_request_at_once_confirm_it_once_and_send_one_message(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    business = api.business()
    booking_id = request_booking(api, business)
    api.log_in_as_owner(business)
    calendar = api.app.state.adapters.calendar
    real_is_free = calendar.is_free

    def slow_is_free(*args: Any) -> bool:
        free = bool(real_is_free(*args))
        time.sleep(0.3)  # the second tap arrives while the first is still checking
        return free

    monkeypatch.setattr(calendar, "is_free", slow_is_free)

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(
            pool.map(lambda _: act(api, business, booking_id, "approve").status_code, [1, 2])
        )

    assert codes == [200, 409]
    assert saved(api, business).status == "confirmed"
    with Session(api.engine) as session:
        messages = session.scalars(select(Message).where(Message.business_id == business)).all()
    assert len(messages) == 1
    assert len(api.app.state.adapters.email.outbox) == 1


def test_approving_a_request_saved_without_a_quote_stores_the_quote_it_now_gets(api: Api) -> None:
    # Saved while the maps service was down: a distance trip with no quote.
    business = api.business()
    maps = api.app.state.adapters.maps
    api.without_routes()
    booking_id = request_booking(api, business, airport=None, dropoff="500 Park Ave")
    assert saved(api, business).quote is None
    api.app.state.adapters = replace(api.app.state.adapters, maps=maps)
    api.log_in_as_owner(business)

    response = act(api, business, booking_id, "approve")

    booking = saved(api, business)
    assert booking.quote is not None
    assert booking.quote_total == Decimal(booking.quote["total"])
    assert response.json()["quote"]["total"] == booking.quote["total"]
