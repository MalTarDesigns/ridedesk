"""S-8.AC-4: no outbound message is created for a request until the owner approves it.

The test walks a request through every other path, an AI draft included, and
checks three places a message could show up: the `messages` table, and the
mock email and SMS outboxes. All stay empty. Then it approves: exactly one
confirmation is stored and emailed, sent only once the booking was committed
as confirmed, and a second tap sends nothing more.
"""

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk import messages
from ridedesk.api.v1 import bookings
from ridedesk.availability import calendar_id
from ridedesk.models import Booking, Message
from tests.api_helpers import Api, local_noon
from tests.test_bookings_api import FIELDS
from tests.test_inbox_api import act, pickup, request_booking
from tests.test_suggestions import DRAFT, UNUSUAL, llm


def outbound(api: Api, business: uuid.UUID) -> list[Any]:
    """Every message stored for the business, and everything the mock senders received."""
    adapters = api.app.state.adapters
    with Session(api.engine) as session:
        rows = list(session.scalars(select(Message).where(Message.business_id == business)))
    return [*rows, *adapters.email.outbox, *adapters.sms.outbox]


def test_no_message_goes_out_for_a_request_until_it_is_approved(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Record the booking's committed status each time a confirmation is sent.
    committed: list[str] = []
    real_send = messages.send_booking_confirmation

    def send(session: Session, adapters: Any, config: Any, booking: Booking) -> Any:
        with Session(api.engine) as fresh:
            committed.append(fresh.get_one(Booking, booking.id).status)
        return real_send(session, adapters, config, booking)

    monkeypatch.setattr(bookings, "send_booking_confirmation", send)
    business = api.business(overrides=UNUSUAL)

    # A customer sends an unusual request, and the AI drafts a reply for it.
    llm(api).queue(DRAFT)
    request = request_booking(api, business, passengers=8)
    assert api.bookings(business)[0].ai_suggestion["status"] == "ready"  # type: ignore[index]
    # Two more requests: one the owner will decline, one whose time gets taken.
    declined = request_booking(api, business, pickup_at=local_noon(40))
    clashing = request_booking(api, business, pickup_at=local_noon(41))
    api.app.state.adapters.calendar.add_event(
        calendar_id(business), pickup(41), pickup(41) + timedelta(hours=1), "another ride"
    )
    api.log_in_as_owner(business)

    # The owner reads the inbox, makes a bad edit, declines one, and cannot approve another.
    assert len(api.client.get(f"/v1/businesses/{business}/inbox").json()["requests"]) == 3
    bad_edit = {"fields": {**FIELDS, "passengers": "lots"}}
    assert act(api, business, request, "approve", bad_edit).status_code == 422
    assert act(api, business, declined, "decline").status_code == 200
    assert act(api, business, clashing, "approve").status_code == 409

    assert outbound(api, business) == []
    assert committed == []

    # Approval is the gate: one confirmation, stored and emailed, after the commit.
    response = act(api, business, request, "approve")
    assert response.status_code == 200
    assert response.json()["confirmation"] == {"sent": True, "problem": None}
    assert committed == ["confirmed"]
    [message, email] = outbound(api, business)
    assert (message.booking_id, message.type, message.status) == (
        uuid.UUID(request),
        "confirmation",
        "sent",
    )
    assert email.to == FIELDS["email"]

    # A second tap sends nothing more.
    assert act(api, business, request, "approve").status_code == 409
    assert len(outbound(api, business)) == 2
    assert committed == ["confirmed"]
