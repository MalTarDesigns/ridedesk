"""The owner's reminder queue: list, approve and skip, from the dashboard."""

import dataclasses
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.messages import DisabledEmail, EmailMessage, MockEmail
from ridedesk.config.loader import resolve_config, save_overrides
from ridedesk.messages import send_booking_confirmation
from ridedesk.models import Booking, BookingStatus, Business, Message, OnlinePaymentLink
from ridedesk.reminders import create_due_reminders
from tests.api_helpers import Api
from tests.test_reminders import (
    LINK_TEMPLATE,
    FailingEmail,
    LinkPayments,
    add_booking,
    card_on,
    priced,
)


def car_service(api: Api, overrides: dict[str, Any] | None = None) -> uuid.UUID:
    return api.business(vertical="car_service", overrides=overrides)


def remind(api: Api, business_id: uuid.UUID, hours_ahead: float = 3) -> tuple[str, str]:
    """A confirmed, priced ride inside the window, with its pending reminder. Returns both ids."""
    with Session(api.engine) as session:
        business = session.get_one(Business, business_id)
        booking = priced(
            session,
            add_booking(session, business, datetime.now(UTC) + timedelta(hours=hours_ahead)),
        )
        create_due_reminders(session, api.app.state.adapters, api.verticals_dir, datetime.now(UTC))
        reminder = session.scalars(
            select(Message).where(Message.booking_id == booking.id, Message.type == "reminder")
        ).one()
        return str(booking.id), str(reminder.id)


def outbox(api: Api) -> list[EmailMessage]:
    email = api.app.state.adapters.email
    assert isinstance(email, MockEmail)
    return email.outbox


def url(business_id: uuid.UUID, reminder_id: Any = None, action: str = "") -> str:
    base = f"/v1/businesses/{business_id}/reminders"
    return f"{base}/{reminder_id}/{action}" if reminder_id else base


def set_booking_status(api: Api, booking_id: str, status: BookingStatus) -> None:
    with Session(api.engine) as session:
        session.get_one(Booking, uuid.UUID(booking_id)).status = status
        session.commit()


def test_the_owner_sees_pending_reminders_soonest_first(api: Api) -> None:
    business = car_service(api)
    later_booking, later = remind(api, business, hours_ahead=20)
    sooner_booking, sooner = remind(api, business, hours_ahead=2)
    api.log_in_as_owner(business)

    response = api.client.get(url(business))

    assert response.status_code == 200
    rows = response.json()
    assert [(r["id"], r["booking_id"]) for r in rows] == [
        (sooner, sooner_booking),
        (later, later_booking),
    ]
    first = rows[0]
    assert first["recipient"] == "ana@example.com"
    assert first["subject"].startswith("Reminder: your ride on ")
    assert "Hi Ana Ruiz" in first["body"]
    assert set(first) == {
        "id",
        "booking_id",
        "pickup_at",
        "recipient",
        "subject",
        "body",
        "created_at",
    }


def test_a_cancelled_ride_drops_out_of_the_queue(api: Api) -> None:
    business = car_service(api)
    booking, _ = remind(api, business)
    set_booking_status(api, booking, BookingStatus.CANCELLED)
    api.log_in_as_owner(business)

    assert api.client.get(url(business)).json() == []


def test_approving_sends_the_reminder_once(api: Api) -> None:
    business = car_service(api)
    _, reminder = remind(api, business)
    api.log_in_as_owner(business)

    response = api.client.post(url(business, reminder, "approve"))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == reminder
    assert body["type"] == "reminder"
    assert body["status"] == "sent"
    assert body["sent_at"] is not None
    [email] = outbox(api)
    assert email.to == "ana@example.com"
    assert email.subject == body["subject"]
    # The message id is the provider's idempotency key, so a retried send goes out once.
    assert email.idempotency_key == reminder
    assert api.client.get(url(business)).json() == []

    again = api.client.post(url(business, reminder, "approve"))

    assert again.status_code == 409
    assert again.json() == {"detail": "This reminder is already sent"}
    assert len(outbox(api)) == 1


def test_skipping_sends_nothing_and_cannot_be_undone_by_approving(api: Api) -> None:
    business = car_service(api)
    _, reminder = remind(api, business)
    api.log_in_as_owner(business)

    response = api.client.post(url(business, reminder, "skip"))

    assert response.status_code == 200
    assert response.json()["status"] == "skipped"
    assert outbox(api) == []
    assert api.client.get(url(business)).json() == []
    late = api.client.post(url(business, reminder, "approve"))
    assert late.status_code == 409
    assert late.json() == {"detail": "This reminder is already skipped"}


def test_a_ride_cancelled_since_cannot_be_reminded(api: Api) -> None:
    business = car_service(api)
    booking, reminder = remind(api, business)
    set_booking_status(api, booking, BookingStatus.CANCELLED)
    api.log_in_as_owner(business)

    response = api.client.post(url(business, reminder, "approve"))

    assert response.status_code == 409
    assert response.json() == {"detail": "This ride is no longer coming up"}
    assert outbox(api) == []


def test_a_provider_failure_comes_back_as_failed(api: Api) -> None:
    business = car_service(api)
    _, reminder = remind(api, business)
    api.app.state.adapters = dataclasses.replace(api.app.state.adapters, email=FailingEmail())
    api.log_in_as_owner(business)

    response = api.client.post(url(business, reminder, "approve"))

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["error"] == "provider is down"


def test_email_turned_off_refuses_the_approval(api: Api) -> None:
    business = car_service(api)
    _, reminder = remind(api, business)
    api.app.state.adapters = dataclasses.replace(api.app.state.adapters, email=DisabledEmail())
    api.log_in_as_owner(business)

    response = api.client.post(url(business, reminder, "approve"))

    assert response.status_code == 409
    assert response.json() == {"detail": "email is turned off for this deployment"}
    # Still pending, so it can be sent once email is back.
    with Session(api.engine) as session:
        assert session.get_one(Message, uuid.UUID(reminder)).status == "pending"


def test_the_queue_needs_the_owner_to_be_logged_in(api: Api) -> None:
    business = car_service(api)
    _, reminder = remind(api, business)

    assert api.client.get(url(business)).status_code == 401
    assert api.client.post(url(business, reminder, "approve")).status_code == 401
    assert api.client.post(url(business, reminder, "skip")).status_code == 401
    assert outbox(api) == []


def test_an_owner_cannot_see_or_act_on_another_business_reminders(api: Api) -> None:
    mine, theirs = car_service(api), car_service(api)
    _, their_reminder = remind(api, theirs)
    api.log_in_as_owner(mine)

    assert api.client.get(url(mine)).json() == []
    assert api.client.get(url(theirs)).status_code == 404
    for action in ("approve", "skip"):
        assert api.client.post(url(theirs, their_reminder, action)).status_code == 404
        # Their reminder id under my own business id finds nothing either.
        crossed = api.client.post(url(mine, their_reminder, action))
        assert crossed.status_code == 404
        assert crossed.json() == {"detail": "No such reminder"}
    assert outbox(api) == []


def test_only_reminders_can_be_approved_here(api: Api) -> None:
    business = car_service(api)
    booking_id, _ = remind(api, business)
    with Session(api.engine) as session:
        booking = session.get_one(Booking, uuid.UUID(booking_id))
        config = resolve_config(session, session.get_one(Business, business), api.verticals_dir)
        confirmation_id = send_booking_confirmation(
            session, api.app.state.adapters, config, booking
        ).id
    api.log_in_as_owner(business)

    assert api.client.post(url(business, confirmation_id, "approve")).status_code == 404
    assert api.client.post(url(business, uuid.uuid4(), "skip")).status_code == 404


def reminder_links(api: Api, reminder: str) -> list[OnlinePaymentLink]:
    with Session(api.engine) as session:
        return list(
            session.scalars(
                select(OnlinePaymentLink).where(OnlinePaymentLink.message_id == uuid.UUID(reminder))
            )
        )


def test_skipping_turns_off_the_reminders_payment_links(api: Api) -> None:
    payments = LinkPayments()
    api.app.state.adapters = dataclasses.replace(api.app.state.adapters, payments=payments)
    business = car_service(api, card_on(**LINK_TEMPLATE))
    _, reminder = remind(api, business)
    [link] = reminder_links(api, reminder)
    assert link.active is True
    api.log_in_as_owner(business)

    assert api.client.post(url(business, reminder, "skip")).status_code == 200

    [link] = reminder_links(api, reminder)
    assert link.active is False
    assert payments.deactivated == [link.provider_reference]


def test_approving_sends_the_current_wording_and_a_fresh_link(api: Api) -> None:
    payments = LinkPayments()
    api.app.state.adapters = dataclasses.replace(api.app.state.adapters, payments=payments)
    business = car_service(api, card_on(**LINK_TEMPLATE))
    _, reminder = remind(api, business)
    [old_link] = reminder_links(api, reminder)
    # The owner rewords the reminder after the job wrote it.
    with Session(api.engine) as session:
        save_overrides(
            session,
            session.get_one(Business, business),
            card_on(
                templates={
                    "reminder": {
                        "subject": "See you soon, {name}",
                        "body": "{payment_instructions}",
                    }
                }
            ),
            api.verticals_dir,
        )
        session.commit()
    api.log_in_as_owner(business)

    response = api.client.post(url(business, reminder, "approve"))

    assert response.status_code == 200
    assert response.json()["subject"] == "See you soon, Ana Ruiz"
    [email] = outbox(api)
    assert email.subject == "See you soon, Ana Ruiz"
    # Still the same message, so its id stays the provider's idempotency key.
    assert email.idempotency_key == reminder
    links = {link.provider_reference: link.active for link in reminder_links(api, reminder)}
    assert links[old_link.provider_reference] is False
    [fresh] = [ref for ref, active in links.items() if active]
    assert fresh in email.body


def test_two_approvals_at_once_send_one_email(api: Api) -> None:
    business = car_service(api)
    _, reminder = remind(api, business)
    api.log_in_as_owner(business)
    clients = [
        TestClient(api.app, base_url="https://testserver", cookies=api.client.cookies)
        for _ in range(2)
    ]

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(
            pool.map(lambda c: c.post(url(business, reminder, "approve")).status_code, clients)
        )

    assert statuses == [200, 409]
    assert len(outbox(api)) == 1


def test_a_ride_that_has_started_cannot_be_reminded(api: Api) -> None:
    business = car_service(api)
    booking, reminder = remind(api, business)
    with Session(api.engine) as session:
        session.get_one(Booking, uuid.UUID(booking)).pickup_at = datetime.now(UTC) - timedelta(
            minutes=5
        )
        session.commit()
    api.log_in_as_owner(business)

    response = api.client.post(url(business, reminder, "approve"))

    assert response.status_code == 409
    assert response.json() == {"detail": "This ride is no longer coming up"}
    assert outbox(api) == []
