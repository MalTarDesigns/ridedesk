"""The owner's list of what went out for a booking."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from ridedesk.adapters.registry import Adapters
from ridedesk.config.loader import resolve_config
from ridedesk.messages import DriverContact, send_booking_confirmation, send_driver_details
from ridedesk.models import Booking, Business, Channel
from tests.api_helpers import Api
from tests.test_bookings_api import book


def send_both(api: Api, booking_id: str) -> None:
    """A confirmation to the customer, then the ride details to a driver by SMS."""
    adapters: Adapters = api.app.state.adapters
    with Session(api.engine) as session:
        booking = session.get_one(Booking, uuid.UUID(booking_id))
        business = session.get_one(Business, booking.business_id)
        config = resolve_config(session, business, api.verticals_dir)
        send_booking_confirmation(session, adapters, config, booking)
        driver = DriverContact(name="Sam", phone="+1 555 0199")
        send_driver_details(session, adapters, config, booking, driver, Channel.SMS)


def messages_url(business: uuid.UUID, booking_id: Any) -> str:
    return f"/v1/businesses/{business}/bookings/{booking_id}/messages"


def test_the_owner_sees_what_went_out_newest_first(api: Api) -> None:
    business = api.business()
    booking_id = api.requested_id(business, book(api, business))
    send_both(api, booking_id)
    api.log_in_as_owner(business)

    response = api.client.get(messages_url(business, booking_id))

    assert response.status_code == 200
    rows = response.json()
    assert [(m["type"], m["channel"], m["recipient_kind"]) for m in rows] == [
        ("driver_assignment", "sms", "driver"),
        ("confirmation", "email", "customer"),
    ]
    confirmation = rows[1]
    assert confirmation["booking_id"] == booking_id
    assert confirmation["recipient"] == "ada@example.com"
    assert confirmation["subject"] == "Booked"
    assert confirmation["body"] == "See you soon."
    assert confirmation["status"] == "sent"
    assert confirmation["provider_message_id"].startswith("mock-email-")
    assert confirmation["sent_at"] is not None
    assert confirmation["error"] is None
    assert set(confirmation) == {
        "id",
        "booking_id",
        "channel",
        "recipient",
        "recipient_kind",
        "type",
        "subject",
        "body",
        "status",
        "provider_message_id",
        "sent_at",
        "error",
        "created_at",
    }


def test_a_booking_with_nothing_sent_has_an_empty_list(api: Api) -> None:
    business = api.business()
    booking_id = api.requested_id(business, book(api, business))
    api.log_in_as_owner(business)

    response = api.client.get(messages_url(business, booking_id))

    assert response.status_code == 200
    assert response.json() == []


def test_the_messages_need_the_owner_to_be_logged_in(api: Api) -> None:
    business = api.business()
    booking_id = api.requested_id(business, book(api, business))
    send_both(api, booking_id)

    response = api.client.get(messages_url(business, booking_id))

    assert response.status_code == 401
    assert response.json() == {"detail": "Not logged in"}


def test_an_owner_cannot_read_another_business_messages(api: Api) -> None:
    mine, theirs = api.business(), api.business()
    their_booking_id = api.requested_id(theirs, book(api, theirs))
    send_both(api, their_booking_id)
    api.log_in_as_owner(mine)

    direct = api.client.get(messages_url(theirs, their_booking_id))
    # Their booking id under my own business id finds nothing either.
    crossed = api.client.get(messages_url(mine, their_booking_id))

    # 404, not 403, so another tenant's ids are not confirmed to exist.
    assert direct.status_code == 404
    assert crossed.status_code == 404
    assert crossed.json() == {"detail": "No such booking"}


def test_an_unknown_booking_is_404(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.get(messages_url(business, uuid.uuid4()))

    assert response.status_code == 404
