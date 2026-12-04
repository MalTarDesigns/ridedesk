import dataclasses
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ridedesk.adapters.messages import EmailMessage, MockEmail, MockSms, SendResult
from ridedesk.adapters.payments import MockPayments, PaymentLink
from ridedesk.adapters.registry import Adapters, build_adapters
from ridedesk.config import validate_config
from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig
from ridedesk.messages import (
    DriverContact,
    MessageError,
    booking_variables,
    render_message,
    send_booking_confirmation,
    send_driver_details,
)
from ridedesk.models import (
    Booking,
    BookingStatus,
    Business,
    Channel,
    Message,
    OnlinePaymentLink,
)
from ridedesk.payments import booking_number
from ridedesk.templates import STANDARD_VARIABLES
from tests.factories import minimal_config, suite_settings

VERTICALS = Path(__file__).resolve().parent.parent / "verticals"
TIMEZONE = "America/New_York"
# 23:30 UTC on 5 December is 6:30 PM in New York.
PICKUP = datetime(2026, 12, 5, 23, 30, tzinfo=UTC)


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def adapters() -> Adapters:
    return build_adapters(suite_settings())


def outbox(adapters: Adapters) -> list[Any]:
    assert isinstance(adapters.email, MockEmail)
    assert isinstance(adapters.sms, MockSms)
    return [*adapters.email.outbox, *adapters.sms.outbox]


@pytest.fixture
def car_service() -> BusinessConfig:
    return load_vertical("car_service", VERTICALS)


def make_booking(
    session: Session, fields: dict[str, Any], *, total: str | None = "120.00"
) -> Booking:
    business = Business(
        slug=f"msg-{uuid.uuid4().hex[:8]}", name="X", timezone=TIMEZONE, vertical="car_service"
    )
    session.add(business)
    session.flush()
    booking = Booking(
        business_id=business.id,
        source="online",
        status=BookingStatus.CONFIRMED,
        pickup_at=PICKUP,
        ride_ends_at=PICKUP + timedelta(hours=1),
        fields={"pickup_at": PICKUP.isoformat(), **fields},
        quote={"currency": "USD", "lines": [], "total": total} if total else None,
        quote_total=Decimal(total) if total else None,
        flags=[],
    )
    session.add(booking)
    session.commit()
    return booking


CUSTOMER = {
    "name": "Ana Ruiz",
    "phone": "+1 555 0142",
    "email": "ana@example.com",
    "trip_type": "airport",
    "pickup": "10 Main St",
    "passengers": 2,
    "vehicle_class": "suv",
}


def test_every_configured_message_type_renders_for_a_booking(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    business = session.get_one(Business, booking.business_id)

    assert car_service.templates, "expected templates in car_service.yaml"
    for kind in car_service.templates:
        subject, body = render_message(car_service, business, booking, kind)

        assert subject, kind
        assert body, kind
        assert "{" not in subject + body, kind

    subject, body = render_message(car_service, business, booking, "confirmation")
    assert subject == "Your ride on Sat 5 Dec 2026, 6:30 PM is confirmed"
    assert "Hi Ana Ruiz, your Luxury SUV is booked for Sat 5 Dec 2026, 6:30 PM" in body
    assert "from 10 Main St. Estimated total: USD 120.00." in body
    assert "Zelle: Send the total by Zelle" in body
    assert f"Booking number: {booking_number(booking)}" in body


def test_the_variables_cover_every_standard_name(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    business = session.get_one(Business, booking.business_id)

    variables = booking_variables(car_service, business, booking)

    assert set(variables) == STANDARD_VARIABLES | {f.key for f in car_service.form_fields}


def test_a_left_out_optional_field_is_empty_and_a_missing_quote_is_named(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total=None)
    business = session.get_one(Business, booking.business_id)

    variables = booking_variables(car_service, business, booking)

    assert variables["notes"] == ""
    assert variables["quote_total"] == "to be confirmed"
    assert variables["pickup_time"] == "6:30 PM"


@pytest.mark.parametrize("total", ["120.00", None])
def test_the_owners_price_is_the_total_the_customer_is_told(
    session: Session, car_service: BusinessConfig, total: str | None
) -> None:
    booking = make_booking(session, CUSTOMER, total=total)
    booking.owner_price = Decimal("150.00")
    business = session.get_one(Business, booking.business_id)

    variables = booking_variables(car_service, business, booking)

    assert variables["quote_total"] == "USD 150.00"


def test_payment_instructions_list_only_enabled_manual_methods(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    business = session.get_one(Business, booking.business_id)

    lines = booking_variables(car_service, business, booking)["payment_instructions"].splitlines()

    assert [line.split(":")[0] for line in lines] == [
        "Payment reference",
        "Zelle",
        "Cash App",
        "Cash",
    ]


def test_a_confirmation_is_emailed_and_stored(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)

    message = send_booking_confirmation(session, adapters, car_service, booking)

    [email] = outbox(adapters)
    assert isinstance(email, EmailMessage)
    assert email.to == "ana@example.com"
    assert email.reply_to == car_service.profile.contact.email
    stored = session.scalars(select(Message).where(Message.booking_id == booking.id)).one()
    assert stored.id == message.id
    assert (stored.channel, stored.recipient_kind, stored.type) == (
        "email",
        "customer",
        "confirmation",
    )
    assert (stored.subject, stored.body) == (email.subject, email.body)
    assert stored.status == "sent"
    assert stored.provider_message_id and stored.provider_message_id.startswith("mock-email-")
    assert stored.sent_at is not None
    assert stored.error is None


class DownEmail:
    def send(self, message: EmailMessage) -> SendResult:
        raise RuntimeError("provider unavailable")


def test_a_provider_failure_is_stored_not_raised(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    down = dataclasses.replace(adapters, email=DownEmail())

    message = send_booking_confirmation(session, down, car_service, booking)

    assert message.status == "failed"
    assert message.error == "provider unavailable"
    assert message.sent_at is None
    assert message.provider_message_id is None
    assert message.body  # what would have gone out is kept


def test_a_missing_template_is_stored_as_failed(session: Session, adapters: Adapters) -> None:
    data = minimal_config()
    data["form_fields"].append({"key": "email", "label": "Email", "type": "email"})
    data["templates"] = {}
    config = validate_config(data, source="test")
    booking = make_booking(session, {"pickup": "1 A St", "email": "ana@example.com"})

    message = send_booking_confirmation(session, adapters, config, booking)

    assert outbox(adapters) == []
    assert message.status == "failed"
    assert message.error == "the config has no 'confirmation' template"


def test_a_booking_without_an_email_is_refused_and_nothing_is_stored(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, {**CUSTOMER, "email": None})

    with pytest.raises(MessageError, match="no customer email"):
        send_booking_confirmation(session, adapters, car_service, booking)

    assert outbox(adapters) == []
    assert session.scalars(select(Message).where(Message.booking_id == booking.id)).all() == []


def test_driver_details_go_by_sms_with_the_subject_first(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, {**CUSTOMER, "notes": "Child seat"})
    driver = DriverContact(name="Sam", phone="+1 555 0199")

    message = send_driver_details(session, adapters, car_service, booking, driver, Channel.SMS)

    [sms] = outbox(adapters)
    assert sms.to == "+1 555 0199"
    assert sms.body.startswith(f"Ride {booking_number(booking)}: Sat 5 Dec 2026, 6:30 PM\n")
    assert "Passenger Ana Ruiz" in sms.body
    assert "Notes: Child seat" in sms.body
    assert (message.channel, message.recipient_kind, message.status) == ("sms", "driver", "sent")
    assert message.subject is None
    assert message.body == sms.body


def test_driver_details_go_by_email(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    driver = DriverContact(name="Sam", email="sam@example.com")

    message = send_driver_details(session, adapters, car_service, booking, driver, Channel.EMAIL)

    [email] = outbox(adapters)
    assert email.to == "sam@example.com"
    assert message.subject == email.subject
    assert message.status == "sent"


@pytest.mark.parametrize(
    ("driver", "channel", "missing"),
    [
        (DriverContact(name="Sam", email="sam@example.com"), Channel.SMS, "phone number"),
        (DriverContact(name="Sam", phone="+1 555 0199"), Channel.EMAIL, "email"),
    ],
)
def test_a_driver_without_the_chosen_contact_is_refused(
    session: Session,
    adapters: Adapters,
    car_service: BusinessConfig,
    driver: DriverContact,
    channel: Channel,
    missing: str,
) -> None:
    booking = make_booking(session, CUSTOMER)

    with pytest.raises(MessageError, match=f"no {missing}"):
        send_driver_details(session, adapters, car_service, booking, driver, channel)

    assert outbox(adapters) == []


@pytest.mark.parametrize(
    ("setting", "channel", "driver"),
    [
        ("email_provider", Channel.EMAIL, DriverContact(name="Sam", email="sam@example.com")),
        ("sms_provider", Channel.SMS, DriverContact(name="Sam", phone="+1 555 0199")),
    ],
)
def test_a_disabled_channel_is_refused_and_nothing_is_stored(
    session: Session,
    car_service: BusinessConfig,
    setting: str,
    channel: Channel,
    driver: DriverContact,
) -> None:
    adapters = build_adapters(suite_settings(**{setting: "disabled"}))
    booking = make_booking(session, CUSTOMER)

    with pytest.raises(MessageError, match=f"{channel} is turned off"):
        send_driver_details(session, adapters, car_service, booking, driver, channel)

    assert session.scalars(select(Message).where(Message.booking_id == booking.id)).all() == []


def test_a_disabled_sms_channel_leaves_email_working(
    session: Session, car_service: BusinessConfig
) -> None:
    adapters = build_adapters(suite_settings(sms_provider="disabled"))
    booking = make_booking(session, CUSTOMER)

    message = send_booking_confirmation(session, adapters, car_service, booking)

    assert message.status == "sent"


TOO_LONG_EMAIL = "a" * 250 + "@example.com"


def test_a_customer_email_too_long_to_send_is_refused(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    # Stored before the form cap, or written by another path: refused, not truncated.
    booking = make_booking(session, {**CUSTOMER, "email": TOO_LONG_EMAIL})

    with pytest.raises(MessageError, match="longer than 254 characters"):
        send_booking_confirmation(session, adapters, car_service, booking)

    assert outbox(adapters) == []
    assert session.scalars(select(Message).where(Message.booking_id == booking.id)).all() == []


@pytest.mark.parametrize(
    ("driver", "channel"),
    [
        (DriverContact(name="Sam", email=TOO_LONG_EMAIL), Channel.EMAIL),
        (DriverContact(name="Sam", phone="+1 " + "5" * 300), Channel.SMS),
    ],
)
def test_a_driver_contact_too_long_to_send_is_refused(
    session: Session,
    adapters: Adapters,
    car_service: BusinessConfig,
    driver: DriverContact,
    channel: Channel,
) -> None:
    booking = make_booking(session, CUSTOMER)

    with pytest.raises(MessageError, match="longer than 254 characters"):
        send_driver_details(session, adapters, car_service, booking, driver, channel)

    assert outbox(adapters) == []


def test_a_send_does_not_commit_the_callers_pending_changes(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    booking.status = BookingStatus.DECLINED  # the caller's change, not yet committed

    send_booking_confirmation(session, adapters, car_service, booking)

    assert session.in_transaction()
    assert booking.status == BookingStatus.DECLINED
    with Session(session.get_bind()) as elsewhere:
        stored = elsewhere.get_one(Booking, booking.id)
        assert stored.status == BookingStatus.CONFIRMED  # still only the caller's


def test_the_record_of_a_send_survives_the_callers_rollback(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    booking_id = booking.id
    booking.status = BookingStatus.DECLINED

    message = send_booking_confirmation(session, adapters, car_service, booking)
    session.rollback()

    assert session.get_one(Booking, booking_id).status == BookingStatus.CONFIRMED
    with Session(session.get_bind()) as elsewhere:
        stored = elsewhere.get_one(Message, message.id)
        assert (stored.status, stored.booking_id) == ("sent", booking_id)


def test_an_email_carries_its_message_id_as_the_idempotency_key(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)

    message = send_booking_confirmation(session, adapters, car_service, booking)

    [email] = outbox(adapters)
    assert email.idempotency_key == str(message.id)


class NoIdEmail:
    def send(self, message: EmailMessage) -> SendResult:
        return SendResult(provider_message_id=None)


def test_a_send_the_provider_accepted_without_an_id_is_stored_as_sent(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    no_id = dataclasses.replace(adapters, email=NoIdEmail())

    message = send_booking_confirmation(session, no_id, car_service, booking)

    assert (message.status, message.provider_message_id) == ("sent", None)
    assert message.sent_at is not None


def test_a_rendered_subject_is_one_line(session: Session, car_service: BusinessConfig) -> None:
    # A line break in a subject would let a customer's text add email headers.
    booking = make_booking(session, {**CUSTOMER, "name": "Ana\r\nBcc: x@example.com\t Ruiz "})
    business = session.get_one(Business, booking.business_id)

    subject, _ = render_message(car_service, business, booking, "request_received")

    assert subject == "We got your request, Ana Bcc: x@example.com Ruiz"
    assert "\n" not in subject and "\r" not in subject


def test_the_drivers_message_names_the_drop_off(
    session: Session, car_service: BusinessConfig
) -> None:
    ride = make_booking(session, {**CUSTOMER, "dropoff": "JFK Terminal 4"})
    business = session.get_one(Business, ride.business_id)

    _, body = render_message(car_service, business, ride, "driver_assignment")

    assert "at 10 Main St. Drop-off JFK Terminal 4." in body


class CountingPayments(MockPayments):
    def __init__(self) -> None:
        self.links = 0

    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        self.links += 1
        return super().create_link(amount, currency, reference, metadata=metadata)


def test_only_a_sent_confirmation_creates_a_payment_link(
    session: Session, adapters: Adapters, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    methods = [
        m.model_copy(update={"enabled": m.key == "card"}) for m in car_service.payment_methods
    ]
    config = car_service.model_copy(update={"payment_methods": methods})
    payments = CountingPayments()
    adapters = dataclasses.replace(adapters, payments=payments)
    business = session.get_one(Business, booking.business_id)

    confirmation = send_booking_confirmation(session, adapters, config, booking)
    send_driver_details(
        session,
        adapters,
        config,
        booking,
        DriverContact(name="Sam", phone="+1 555 0100"),
        Channel.SMS,
    )
    _, preview = render_message(config, business, booking, "confirmation")

    assert payments.links == 1  # the driver message and the preview made none
    assert "Card: Pay securely online" in confirmation.body
    assert "https://pay.example.test/mock-pay-" in confirmation.body
    assert "Card: a payment link is added when sent." in preview
    assert "pay.example.test" not in preview
    # The link row names the message that carried it (S-14), so a message's own
    # links can be turned off without touching the booking's other links.
    session.expire_all()
    [link] = session.scalars(
        select(OnlinePaymentLink).where(OnlinePaymentLink.booking_id == booking.id)
    )
    assert link.message_id == confirmation.id
