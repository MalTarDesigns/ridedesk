"""Online payment links are stored, and turned off when they should no longer be paid (S-13).

A link is kept with its booking, method and amount when a confirmation goes
out. It is deactivated at the provider when the booking is declined or the
online method is turned off, so a customer cannot pay for a ride that will not
happen or by a method the owner stopped taking.
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.payments import MockPayments
from ridedesk.models import Booking, OnlinePaymentLink
from ridedesk.payments import deactivate_links
from tests.api_helpers import Api
from tests.test_bookings_api import book
from tests.test_settings_api import as_update, load, save

CARD = {
    "key": "card",
    "kind": "automatic",
    "display_name": "Card",
    "instructions": "Pay online.",
    "deposit_percent": "25",
    "enabled": True,
}
CASH = {
    "key": "cash",
    "kind": "manual",
    "display_name": "Cash",
    "instructions": "Pay the driver.",
    "enabled": True,
}


CONFIRMATION = {"subject": "Booked", "body": "See you soon.\n\n{payment_instructions}"}


def owner_with_request(api: Api) -> tuple[uuid.UUID, str]:
    business = api.business(
        overrides={"payment_methods": [CASH, CARD], "templates": {"confirmation": CONFIRMATION}}
    )
    booking_id = api.requested_id(business, book(api, business))
    api.log_in_as_owner(business)
    return business, booking_id


def act(api: Api, business: uuid.UUID, booking_id: str, action: str) -> Any:
    return api.client.post(f"/v1/businesses/{business}/bookings/{booking_id}/{action}")


def links(api: Api, business: uuid.UUID) -> list[OnlinePaymentLink]:
    with Session(api.engine) as session:
        query = select(OnlinePaymentLink).where(OnlinePaymentLink.business_id == business)
        return list(session.scalars(query))


def add_link(api: Api, business: uuid.UUID, booking_id: str, reference: str) -> None:
    with Session(api.engine) as session:
        session.add(
            OnlinePaymentLink(
                business_id=business,
                booking_id=uuid.UUID(booking_id),
                method="card",
                provider_reference=reference,
                amount=Decimal("36.00"),
                currency="USD",
            )
        )
        session.commit()


def mock_payments(api: Api) -> MockPayments:
    payments = api.app.state.adapters.payments
    assert isinstance(payments, MockPayments)
    return payments


def test_a_sent_confirmation_keeps_its_link(api: Api) -> None:
    business, booking_id = owner_with_request(api)

    assert act(api, business, booking_id, "approve").status_code == 200

    [link] = links(api, business)
    assert str(link.booking_id) == booking_id
    assert link.provider_reference.startswith("mock-pay-")
    assert (link.method, link.amount, link.currency, link.active) == (
        "card",
        Decimal("36.00"),  # the 25% deposit of 144.00
        "USD",
        True,
    )


def test_declining_a_booking_deactivates_its_links(api: Api) -> None:
    business, booking_id = owner_with_request(api)
    add_link(api, business, booking_id, "plink_test_declined")

    assert act(api, business, booking_id, "decline").status_code == 200

    [link] = links(api, business)
    assert link.active is False
    assert mock_payments(api).deactivated == ["plink_test_declined"]


def test_turning_the_card_method_off_deactivates_its_links(api: Api) -> None:
    business, booking_id = owner_with_request(api)
    add_link(api, business, booking_id, "plink_test_card_off")
    update = as_update(load(api, business))
    for method in update["payment_methods"]:
        method["enabled"] = method["key"] != "card"

    assert save(api, business, update).status_code == 200

    [link] = links(api, business)
    assert link.active is False
    assert mock_payments(api).deactivated == ["plink_test_card_off"]


def test_saving_with_the_card_method_on_leaves_its_links_alone(api: Api) -> None:
    business, booking_id = owner_with_request(api)
    add_link(api, business, booking_id, "plink_test_card_on")

    assert save(api, business, as_update(load(api, business))).status_code == 200

    assert [link.active for link in links(api, business)] == [True]
    assert mock_payments(api).deactivated == []


class DownPayments(MockPayments):
    def deactivate_link(self, provider_reference: str) -> None:
        raise ConnectionError("stripe is down")


def test_a_link_the_provider_could_not_deactivate_stays_active_and_is_logged(
    api: Api, caplog: pytest.LogCaptureFixture
) -> None:
    business, booking_id = owner_with_request(api)
    add_link(api, business, booking_id, "plink_test_down")

    with Session(api.engine) as session:
        booking = session.get_one(Booking, uuid.UUID(booking_id))
        deactivate_links(session, DownPayments(), business_id=business, booking_id=booking.id)
        session.commit()

    assert [link.active for link in links(api, business)] == [True]
    assert "ConnectionError" in caplog.text
