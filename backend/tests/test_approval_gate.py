"""S-8.AC-4: nothing goes out to a customer until the owner approves the request.

Every outbound message passes through `ridedesk.inbox.send_confirmation` (S-11
wires it to the messages table and the email adapter). This test walks a
request through every other path, an AI draft included, and checks that the
hook is never called and the mock email and SMS outboxes stay empty. Then it
approves, and the hook runs once, for that booking, after it is committed.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from ridedesk import inbox
from ridedesk.availability import calendar_id
from ridedesk.models import Booking
from tests.api_helpers import Api, local_noon
from tests.test_bookings_api import FIELDS
from tests.test_inbox_api import act, pickup, request_booking
from tests.test_suggestions import DRAFT, UNUSUAL, llm


class Spy:
    def __init__(self, api: Api) -> None:
        self.api = api
        # (booking id, its status in the database when the hook ran)
        self.calls: list[tuple[uuid.UUID, str]] = []

    def __call__(self, session: Session, booking: Booking) -> None:
        with Session(self.api.engine) as fresh:
            self.calls.append((booking.id, fresh.get_one(Booking, booking.id).status))


def outbound(api: Api, spy: Spy) -> list[object]:
    adapters = api.app.state.adapters
    return [*spy.calls, *adapters.email.outbox, *adapters.sms.outbox]


def test_no_message_goes_out_for_a_request_until_it_is_approved(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = Spy(api)
    monkeypatch.setattr(inbox, "send_confirmation", spy)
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

    assert outbound(api, spy) == []

    # Approval is the gate: the hook runs once, for this booking, already confirmed.
    assert act(api, business, request, "approve").status_code == 200
    assert spy.calls == [(uuid.UUID(request), "confirmed")]

    # A second tap does not send again.
    assert act(api, business, request, "approve").status_code == 409
    assert len(spy.calls) == 1
