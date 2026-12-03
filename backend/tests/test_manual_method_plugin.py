"""A new manual method needs only an adapter and config (S-12.AC-4).

Everything the method needs is in this file: an adapter registered under its
key and a config entry saved as an override. No core module names it, and the
last test checks that.
"""

import uuid
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

import ridedesk
from ridedesk.adapters.payments import MANUAL_METHODS, PaymentDue
from ridedesk.adapters.registry import Adapters
from ridedesk.config.loader import resolve_config
from ridedesk.config.schema import PaymentMethod
from ridedesk.messages import send_booking_confirmation
from ridedesk.models import Booking, Business
from tests.api_helpers import Api
from tests.test_bookings_api import book

KEY = "fake_wallet"


class FakeWallet:
    """A made-up wallet app whose customers pay to a code, not a handle."""

    def instructions(self, method: PaymentMethod, due: PaymentDue) -> str:
        return f"{method.display_name}: open the app and pay code W-{due.reference}."


FAKE_METHOD = {
    "key": KEY,
    "kind": "manual",
    "display_name": "Fake Wallet",
    "instructions": "Not used: the adapter words this method.",
    "enabled": True,
}
CONFIRMATION = {
    "subject": "Booked",
    "body": "Ride {booking_number}.\n\n{payment_instructions}",
}


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(MANUAL_METHODS, KEY, FakeWallet())


def business_with_fake_method(api: Api) -> uuid.UUID:
    return api.business(
        overrides={"payment_methods": [FAKE_METHOD], "templates": {"confirmation": CONFIRMATION}}
    )


@pytest.mark.usefixtures("registered")
def test_the_confirmation_words_the_new_method_through_its_adapter(api: Api) -> None:
    business_id = business_with_fake_method(api)
    booking_id = uuid.UUID(api.requested_id(business_id, book(api, business_id)))
    adapters: Adapters = api.app.state.adapters

    with Session(api.engine) as session:
        booking = session.get_one(Booking, booking_id)
        business = session.get_one(Business, business_id)
        config = resolve_config(session, business, api.verticals_dir)
        message = send_booking_confirmation(session, adapters, config, booking)
        status, body = message.status, message.body

    number = booking_id.hex[:8].upper()
    assert status == "sent"
    assert body.splitlines() == [
        f"Ride {number}.",
        "",
        f"Payment reference: {number} (put it in the memo or note)",
        f"Fake Wallet: open the app and pay code W-{number}.",
    ]


@pytest.mark.usefixtures("registered")
def test_the_owner_marks_the_new_method_paid(api: Api) -> None:
    business_id = business_with_fake_method(api)
    booking_id = api.requested_id(business_id, book(api, business_id))
    api.log_in_as_owner(business_id)
    url = f"/v1/businesses/{business_id}/bookings/{booking_id}/payments"

    response = api.client.post(
        url, json={"method": KEY, "amount": "144.00", "idempotency_key": str(uuid.uuid4())}
    )

    assert response.status_code == 201
    summary = response.json()
    assert summary["status"] == "paid_in_full"
    assert summary["payments"][0]["method_name"] == "Fake Wallet"
    assert [m["key"] for m in summary["methods"]] == [KEY]


def test_no_core_module_names_the_new_method() -> None:
    core = Path(ridedesk.__file__).parent
    assert not [path for path in core.rglob("*.py") if KEY in path.read_text()]
