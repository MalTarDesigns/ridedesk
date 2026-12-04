"""The owner's drivers, assigning them to rides, and the no-driver warning."""

import dataclasses
import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.messages import SendResult, SmsMessage
from ridedesk.adapters.registry import build_adapters
from ridedesk.models import Booking, BookingSource, BookingStatus, Message
from tests.api_helpers import TIMEZONE, Api
from tests.factories import suite_settings
from tests.test_bookings_api import book

LOCAL = ZoneInfo(TIMEZONE)


def drivers_url(business_id: uuid.UUID) -> str:
    return f"/v1/businesses/{business_id}/drivers"


def assign_url(business_id: uuid.UUID, booking_id: object) -> str:
    return f"/v1/businesses/{business_id}/bookings/{booking_id}/driver"


def add_driver(api: Api, business_id: uuid.UUID, **changes: Any) -> Any:
    body = {"name": "Sam Rivera", "phone": "+1 555 0101", "email": None, **changes}
    response = api.client.post(drivers_url(business_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def stored_booking(
    api: Api,
    business_id: uuid.UUID,
    pickup_at: datetime,
    status: BookingStatus = BookingStatus.CONFIRMED,
    driver_id: str | None = None,
) -> str:
    """A booking written straight to the database, at a pickup time relative to now."""
    with Session(api.engine) as session:
        booking = Booking(
            business_id=business_id,
            source=BookingSource.PHONE,
            status=status,
            pickup_at=pickup_at,
            ride_ends_at=pickup_at + timedelta(hours=1),
            fields={"name": "Rider"},
            flags=[],
            driver_id=uuid.UUID(driver_id) if driver_id else None,
        )
        session.add(booking)
        session.commit()
        return str(booking.id)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/drivers"),
        ("POST", "/drivers"),
        ("PUT", f"/drivers/{uuid.uuid4()}"),
        ("PUT", f"/bookings/{uuid.uuid4()}/driver"),
        ("POST", f"/bookings/{uuid.uuid4()}/driver/details"),
    ],
)
def test_every_driver_route_rejects_a_request_that_is_not_logged_in(
    api: Api, method: str, path: str
) -> None:
    business = api.business()

    response = api.client.request(
        method,
        f"/v1/businesses/{business}{path}",
        json={"name": "Sam", "phone": "1", "driver_id": None, "channel": "sms"},
    )

    assert response.status_code == 401


def test_the_owner_adds_a_driver_and_sees_him_listed(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    created = add_driver(api, business, name="  Sam Rivera ", email="sam@example.com")

    assert created["name"] == "Sam Rivera"
    assert created["phone"] == "+1 555 0101"
    assert created["email"] == "sam@example.com"
    assert created["active"] is True
    assert api.client.get(drivers_url(business)).json() == [created]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "   "),
        ("name", "x" * 121),
        ("phone", ""),
        ("phone", "call me"),
        ("phone", "555"),
        ("phone", "+1 555 0101 ext 4"),
        ("phone", "++1 555 0101"),
        ("phone", "1" * 26),
        ("email", "not an email"),
        # One over the 254 characters an email address can have.
        ("email", "a" * 243 + "@example.com"),
    ],
)
def test_a_driver_needs_a_name_a_phone_and_a_valid_email(api: Api, field: str, value: str) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    response = api.client.post(
        drivers_url(business), json={"name": "Sam", "phone": "+1 555 0101", field: value}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


@pytest.mark.parametrize("phone", ["+1 555 0101", "(212) 555-0101", "+44 20 7946 0958", "5550101"])
def test_ordinary_phone_numbers_are_accepted(api: Api, phone: str) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    assert add_driver(api, business, phone=phone)["phone"] == phone


def test_a_blank_email_is_stored_as_none(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)

    assert add_driver(api, business, email=" ")["email"] is None


def test_the_owner_edits_and_deactivates_a_driver_who_stays_on_the_list(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    sam = add_driver(api, business, name="Sam Rivera")
    add_driver(api, business, name="Alex Kim")

    edited = api.client.put(
        f"{drivers_url(business)}/{sam['id']}",
        json={"name": "Sam Rivera", "phone": "+1 555 0199", "email": None, "active": False},
    )

    assert edited.status_code == 200
    assert edited.json()["phone"] == "+1 555 0199"
    assert edited.json()["active"] is False
    # Never deleted: active drivers first, then the deactivated ones.
    listed = api.client.get(drivers_url(business)).json()
    assert [(d["name"], d["active"]) for d in listed] == [
        ("Alex Kim", True),
        ("Sam Rivera", False),
    ]


def test_a_driver_cannot_be_deleted(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    sam = add_driver(api, business)

    response = api.client.delete(f"{drivers_url(business)}/{sam['id']}")

    assert response.status_code == 405
    assert len(api.client.get(drivers_url(business)).json()) == 1


def test_an_owner_cannot_see_or_change_another_businesss_drivers(api: Api) -> None:
    mine, theirs = api.business(), api.business()
    api.log_in_as_owner(theirs)
    their_driver = add_driver(api, theirs)
    api.log_in_as_owner(mine)
    edit = {"name": "Taken", "phone": "+1 555 0199", "email": None, "active": True}

    listing = api.client.get(drivers_url(theirs))
    adding = api.client.post(drivers_url(theirs), json={"name": "X", "phone": "+1 555 0199"})
    # Their driver's id under my own business id is not found either.
    crossed = api.client.put(f"{drivers_url(mine)}/{their_driver['id']}", json=edit)

    assert (listing.status_code, adding.status_code, crossed.status_code) == (404, 404, 404)


def test_the_owner_assigns_changes_and_clears_a_rides_driver(api: Api) -> None:
    business = api.business()
    booking_id = api.requested_id(business, book(api, business))
    api.log_in_as_owner(business)
    sam, alex = add_driver(api, business), add_driver(api, business, name="Alex Kim")

    assigned = api.client.put(assign_url(business, booking_id), json={"driver_id": sam["id"]})
    changed = api.client.put(assign_url(business, booking_id), json={"driver_id": alex["id"]})

    assert assigned.status_code == 200
    assert assigned.json()["driver_id"] == sam["id"]
    assert changed.json()["driver_id"] == alex["id"]
    [saved] = api.bookings(business)
    assert str(saved.driver_id) == alex["id"]

    cleared = api.client.put(assign_url(business, booking_id), json={"driver_id": None})

    assert cleared.json()["driver_id"] is None
    assert api.bookings(business)[0].driver_id is None


def test_an_inactive_driver_cannot_be_assigned(api: Api) -> None:
    business = api.business()
    booking_id = api.requested_id(business, book(api, business))
    api.log_in_as_owner(business)
    sam = add_driver(api, business)
    api.client.put(
        f"{drivers_url(business)}/{sam['id']}",
        json={"name": sam["name"], "phone": sam["phone"], "email": None, "active": False},
    )

    response = api.client.put(assign_url(business, booking_id), json={"driver_id": sam["id"]})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "driver_id"]
    assert api.bookings(business)[0].driver_id is None


def test_another_businesss_driver_cannot_be_assigned(api: Api) -> None:
    mine, theirs = api.business(), api.business()
    api.log_in_as_owner(theirs)
    their_driver = add_driver(api, theirs)
    booking_id = api.requested_id(mine, book(api, mine))
    api.log_in_as_owner(mine)

    response = api.client.put(assign_url(mine, booking_id), json={"driver_id": their_driver["id"]})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "driver_id"]


def test_assigning_on_another_businesss_booking_is_404(api: Api) -> None:
    mine, theirs = api.business(), api.business()
    their_booking_id = api.requested_id(theirs, book(api, theirs))
    api.log_in_as_owner(mine)
    my_driver = add_driver(api, mine)

    response = api.client.put(
        assign_url(mine, their_booking_id), json={"driver_id": my_driver["id"]}
    )

    assert response.status_code == 404
    assert api.bookings(theirs)[0].driver_id is None


def deactivate(api: Api, business_id: uuid.UUID, driver: Any) -> Any:
    body = {"name": driver["name"], "phone": driver["phone"], "email": None, "active": False}
    response = api.client.put(f"{drivers_url(business_id)}/{driver['id']}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_list_can_show_only_rides_that_still_need_a_driver(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    sam, lee = add_driver(api, business), add_driver(api, business, name="Lee Old")
    soon = datetime.now(LOCAL) + timedelta(days=2)
    open_ride = stored_booking(api, business, soon)
    stored_booking(api, business, soon + timedelta(hours=1), driver_id=sam["id"])
    # A cancelled ride will not run, so it needs no driver.
    stored_booking(api, business, soon + timedelta(hours=2), status=BookingStatus.CANCELLED)
    # A ride left with a driver who has since been deactivated needs a new one.
    lees_ride = stored_booking(api, business, soon + timedelta(hours=3), driver_id=lee["id"])
    deactivate(api, business, lee)

    everything = api.client.get(f"/v1/businesses/{business}/bookings")
    unassigned = api.client.get(
        f"/v1/businesses/{business}/bookings", params={"unassigned": "true"}
    )

    assert len(everything.json()) == 4
    assert [b["id"] for b in unassigned.json()] == [open_ride, lees_ride]


def test_a_deactivated_drivers_upcoming_rides_are_warned_about(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    lee = add_driver(api, business, name="Lee Old")
    ride = stored_booking(
        api, business, datetime.now(LOCAL) + timedelta(hours=5), driver_id=lee["id"]
    )
    before = api.client.get(f"/v1/businesses/{business}/bookings/{ride}").json()

    deactivate(api, business, lee)
    after = api.client.get(f"/v1/businesses/{business}/bookings/{ride}").json()

    assert (before["needs_driver"], after["needs_driver"]) == (False, True)


def test_deactivating_says_how_many_upcoming_rides_he_is_still_on(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    lee = add_driver(api, business, name="Lee Old")
    now = datetime.now(LOCAL)
    for hours in (5, 50):
        stored_booking(api, business, now + timedelta(hours=hours), driver_id=lee["id"])
    # Neither a past ride nor a cancelled one counts.
    stored_booking(api, business, now - timedelta(hours=5), driver_id=lee["id"])
    stored_booking(
        api,
        business,
        now + timedelta(hours=8),
        status=BookingStatus.CANCELLED,
        driver_id=lee["id"],
    )

    assert deactivate(api, business, lee)["upcoming_rides"] == 2


def test_rides_inside_the_window_without_a_driver_are_warned_about(api: Api) -> None:
    # Pickup times are written in the business's timezone, a minute either side
    # of the 24 hour edge (the exact edge is covered in test_drivers.py).
    business = api.business()
    api.log_in_as_owner(business)
    sam = add_driver(api, business)
    now = datetime.now(LOCAL)
    inside = stored_booking(api, business, now + timedelta(hours=23, minutes=59))
    outside = stored_booking(api, business, now + timedelta(hours=24, minutes=1))
    assigned = stored_booking(api, business, now + timedelta(hours=2), driver_id=sam["id"])
    cancelled = stored_booking(
        api, business, now + timedelta(hours=3), status=BookingStatus.CANCELLED
    )

    listed = api.client.get(f"/v1/businesses/{business}/bookings").json()
    detail = api.client.get(f"/v1/businesses/{business}/bookings/{inside}").json()

    warned = {b["id"]: b["needs_driver"] for b in listed}
    assert warned == {inside: True, outside: False, assigned: False, cancelled: False}
    assert detail["needs_driver"] is True


def test_the_warning_window_comes_from_the_business_config(api: Api) -> None:
    business = api.business(overrides={"drivers": {"warning_hours": 48}})
    api.log_in_as_owner(business)
    in_30_hours = stored_booking(api, business, datetime.now(LOCAL) + timedelta(hours=30))

    detail = api.client.get(f"/v1/businesses/{business}/bookings/{in_30_hours}").json()

    assert detail["needs_driver"] is True


def test_assigning_a_driver_clears_the_warning(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    sam = add_driver(api, business)
    ride = stored_booking(api, business, datetime.now(LOCAL) + timedelta(hours=5))

    response = api.client.put(assign_url(business, ride), json={"driver_id": sam["id"]})

    assert response.json()["needs_driver"] is False


# The test vertical has no driver template, so these businesses add one.
DRIVER_TEMPLATE = {
    "templates": {
        "driver_assignment": {"subject": "Ride {booking_number}", "body": "Pickup {pickup_time}"}
    }
}


def details_url(business_id: uuid.UUID, booking_id: object) -> str:
    return f"/v1/businesses/{business_id}/bookings/{booking_id}/driver/details"


def ride_with_driver(
    api: Api,
    pickup_in: timedelta = timedelta(days=2),
    status: BookingStatus = BookingStatus.CONFIRMED,
    **driver: Any,
) -> tuple[uuid.UUID, str]:
    """A logged-in owner's ride, two days out unless told otherwise, with a driver on it."""
    business = api.business(overrides=DRIVER_TEMPLATE)
    api.log_in_as_owner(business)
    sam = add_driver(api, business, **driver)
    pickup_at = datetime.now(LOCAL) + pickup_in
    return business, stored_booking(api, business, pickup_at, status, driver_id=sam["id"])


def driver_messages(api: Api, booking_id: str) -> list[Message]:
    with Session(api.engine) as session:
        query = select(Message).where(Message.booking_id == uuid.UUID(booking_id))
        return list(session.scalars(query))


@pytest.mark.parametrize(
    ("channel", "recipient"), [("sms", "+1 555 0101"), ("email", "sam@example.com")]
)
def test_the_owner_sends_the_ride_details_to_the_driver(
    api: Api, channel: str, recipient: str
) -> None:
    business, ride = ride_with_driver(api, email="sam@example.com")

    response = api.client.post(details_url(business, ride), json={"channel": channel})

    assert response.status_code == 200
    assert response.json() == {"sent": True, "problem": None}
    [message] = driver_messages(api, ride)
    assert (message.channel, message.recipient, message.recipient_kind) == (
        channel,
        recipient,
        "driver",
    )
    assert message.type == "driver_assignment"
    assert message.status == "sent"


def test_a_driver_without_an_email_is_told_apart_and_nothing_is_sent(api: Api) -> None:
    business, ride = ride_with_driver(api, email=None)

    response = api.client.post(details_url(business, ride), json={"channel": "email"})

    assert response.status_code == 200
    assert response.json() == {"sent": False, "problem": "The driver has no email address."}
    assert driver_messages(api, ride) == []


def test_a_channel_turned_off_says_so_and_nothing_is_sent(api: Api) -> None:
    business, ride = ride_with_driver(api)
    api.app.state.adapters = build_adapters(suite_settings(sms_provider="disabled"))

    response = api.client.post(details_url(business, ride), json={"channel": "sms"})

    assert response.status_code == 200
    assert response.json() == {"sent": False, "problem": "Sending texts is turned off."}
    assert driver_messages(api, ride) == []


def test_a_failed_send_is_reported_and_stored(api: Api) -> None:
    # No driver template in the test vertical: the attempt is stored as failed.
    business = api.business()
    api.log_in_as_owner(business)
    sam = add_driver(api, business)
    ride = stored_booking(
        api, business, datetime.now(LOCAL) + timedelta(days=2), driver_id=sam["id"]
    )

    response = api.client.post(details_url(business, ride), json={"channel": "sms"})

    assert response.status_code == 200
    # A fixed sentence for the owner; the raw reason stays on the stored message.
    assert response.json() == {
        "sent": False,
        "problem": "The text could not be sent. Try again later.",
    }
    [message] = driver_messages(api, ride)
    assert message.status == "failed"
    assert message.error and "driver_assignment" in message.error


class DownSms:
    def send(self, message: SmsMessage) -> SendResult:
        raise RuntimeError("carrier gateway timed out")


def test_an_sms_provider_failure_is_reported_and_stored(api: Api) -> None:
    business, ride = ride_with_driver(api)
    api.app.state.adapters = dataclasses.replace(api.app.state.adapters, sms=DownSms())

    response = api.client.post(details_url(business, ride), json={"channel": "sms"})

    assert response.status_code == 200
    assert response.json() == {
        "sent": False,
        "problem": "The text could not be sent. Try again later.",
    }
    [message] = driver_messages(api, ride)
    assert (message.status, message.error) == ("failed", "carrier gateway timed out")


def test_a_deactivated_driver_gets_no_details(api: Api) -> None:
    business, ride = ride_with_driver(api)
    [lee] = api.client.get(drivers_url(business)).json()
    deactivate(api, business, lee)

    response = api.client.post(details_url(business, ride), json={"channel": "sms"})

    assert response.status_code == 409
    assert response.json() == {"detail": "Reassign this ride first"}
    assert driver_messages(api, ride) == []


@pytest.mark.parametrize(
    ("pickup_in", "status"),
    [
        (timedelta(hours=-2), BookingStatus.CONFIRMED),
        (timedelta(days=2), BookingStatus.CANCELLED),
        (timedelta(days=2), BookingStatus.DECLINED),
    ],
)
def test_details_are_only_sent_for_rides_still_to_come(
    api: Api, pickup_in: timedelta, status: BookingStatus
) -> None:
    business, ride = ride_with_driver(api, pickup_in=pickup_in, status=status)

    response = api.client.post(details_url(business, ride), json={"channel": "sms"})

    assert response.status_code == 409
    assert response.json() == {"detail": "This ride is not coming up"}
    assert driver_messages(api, ride) == []


def test_sending_details_from_another_site_is_refused(api: Api) -> None:
    business, ride = ride_with_driver(api)

    response = api.client.post(
        details_url(business, ride),
        json={"channel": "sms"},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert driver_messages(api, ride) == []


def test_a_ride_without_a_driver_cannot_send_details(api: Api) -> None:
    business = api.business(overrides=DRIVER_TEMPLATE)
    api.log_in_as_owner(business)
    ride = stored_booking(api, business, datetime.now(LOCAL) + timedelta(days=2))

    response = api.client.post(details_url(business, ride), json={"channel": "sms"})

    assert response.status_code == 409
    assert driver_messages(api, ride) == []


def test_ride_details_for_another_businesss_booking_are_404(api: Api) -> None:
    theirs, their_ride = ride_with_driver(api)
    mine = api.business()
    api.log_in_as_owner(mine)

    crossed = api.client.post(details_url(mine, their_ride), json={"channel": "sms"})
    direct = api.client.post(details_url(theirs, their_ride), json={"channel": "sms"})

    assert (crossed.status_code, direct.status_code) == (404, 404)
    assert driver_messages(api, their_ride) == []
