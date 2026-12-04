"""Customer and driver messages: render a template, send it, store the outcome.

The approval inbox (S-8), phone bookings (S-6) and driver assignment (S-7) each
call one function here. Every attempt is stored in `messages`, sent or failed,
so the owner can see what went out and when.

The send functions never commit the caller's session. Each message row is
written in its own short-lived session on the same database, so the record of
what went out survives even if the caller later rolls back, and the caller's
pending changes stay the caller's to commit. The booking itself must already be
committed, because the message row refers to it.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from ridedesk.adapters.messages import Disabled, EmailMessage, SendResult, SmsMessage
from ridedesk.adapters.payments import PaymentProvider
from ridedesk.adapters.registry import Adapters
from ridedesk.booking_form import MAX_EMAIL
from ridedesk.config.schema import BusinessConfig
from ridedesk.models import (
    Booking,
    Business,
    Channel,
    Message,
    MessageStatus,
    OnlinePaymentLink,
    RecipientKind,
)
from ridedesk.payments import LinkLog, booking_number, payment_instructions
from ridedesk.templates import TemplateError, placeholders, render_text

logger = logging.getLogger(__name__)

# Template keys the core sends. Each vertical's config supplies the text.
CONFIRMATION = "confirmation"
DRIVER_ASSIGNMENT = "driver_assignment"
REMINDER = "reminder"

# Form-field keys the core reads, fixed in the same way as the pricing keys.
CUSTOMER_EMAIL = "email"
VEHICLE_CLASS = "vehicle_class"

# The variable that carries payment links, so a message without it makes none.
PAYMENT_INSTRUCTIONS = "payment_instructions"


class MessageError(ValueError):
    """The message has nowhere to go: no recipient, or its channel is turned off.

    Raised before anything is sent or stored, so the caller can tell the owner.
    """


@dataclass(frozen=True)
class DriverContact:
    """Who drives the ride. A plain contact, so sending needs no drivers table."""

    name: str
    phone: str | None = None
    email: str | None = None


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _clock(moment: datetime) -> str:
    return f"{moment.hour % 12 or 12}:{moment:%M} {'AM' if moment.hour < 12 else 'PM'}"


def _day_and_time(moment: datetime) -> str:
    return f"{moment:%a} {moment.day} {moment:%b %Y}, {_clock(moment)}"


def booking_variables(
    config: BusinessConfig,
    business: Business,
    booking: Booking,
    payments: PaymentProvider | None = None,
) -> dict[str, str]:
    """Every variable a template may use: the form fields, then the standard ones.

    An optional field the customer left out is empty. The standard names are
    `ridedesk.templates.STANDARD_VARIABLES`, and a test holds the two in step.
    With a payments provider, `payment_instructions` includes online payment links.
    """
    local = booking.pickup_at.astimezone(ZoneInfo(business.timezone))
    labels = {vehicle.key: vehicle.label for vehicle in config.vehicle_classes}
    # The owner's own price on a phone booking wins over the calculated quote.
    if booking.owner_price is not None:
        total = f"{config.pricing.currency} {booking.owner_price}"
    elif booking.quote is not None and booking.quote_total is not None:
        total = f"{booking.quote['currency']} {booking.quote_total}"
    else:
        total = "to be confirmed"
    variables = {field.key: _text(booking.fields.get(field.key)) for field in config.form_fields}
    variables.update(
        business_name=config.profile.name,
        business_phone=config.profile.contact.phone,
        business_email=config.profile.contact.email,
        booking_number=booking_number(booking),
        pickup_at=_day_and_time(local),
        pickup_time=_clock(local),
        vehicle_label=labels.get(_text(booking.fields.get(VEHICLE_CLASS)), ""),
        quote_total=total,
        payment_instructions=payment_instructions(config, booking, payments),
    )
    return variables


def render_message(
    config: BusinessConfig,
    business: Business,
    booking: Booking,
    kind: str,
    payments: PaymentProvider | None = None,
) -> tuple[str, str]:
    """The subject and body of one message type for a booking.

    Pass a payments provider only when the message is being sent, so a preview
    creates no payment link. A template without `{payment_instructions}` never
    creates one either.
    """
    template = config.templates.get(kind)
    if template is None:
        raise TemplateError(f"the config has no {kind!r} template")
    if PAYMENT_INSTRUCTIONS not in placeholders(template.subject) + placeholders(template.body):
        payments = None
    variables = booking_variables(config, business, booking, payments)
    # A subject is one line: collapse every run of whitespace, CR and LF included,
    # so a customer's text can never start a new email header.
    subject = " ".join(render_text(template.subject, variables).split())
    return subject, render_text(template.body, variables).strip()


def send_booking_confirmation(
    session: Session, adapters: Adapters, config: BusinessConfig, booking: Booking
) -> Message:
    """Email the customer their confirmation and return the stored message.

    Call it once the booking is saved. It does not commit `session`.
    """
    recipient = _text(booking.fields.get(CUSTOMER_EMAIL)).strip()
    if not recipient:
        raise MessageError("the booking has no customer email")
    return _send(
        session,
        adapters,
        config,
        booking,
        kind=CONFIRMATION,
        channel=Channel.EMAIL,
        recipient=recipient,
        recipient_kind=RecipientKind.CUSTOMER,
    )


def send_driver_details(
    session: Session,
    adapters: Adapters,
    config: BusinessConfig,
    booking: Booking,
    driver: DriverContact,
    channel: Channel,
) -> Message:
    """Send the ride details to the driver by SMS or email; return the stored message.

    It does not commit `session`.
    """
    recipient = (driver.phone if channel == Channel.SMS else driver.email) or ""
    if not recipient.strip():
        wanted = "phone number" if channel == Channel.SMS else "email"
        raise MessageError(f"the driver has no {wanted}")
    return _send(
        session,
        adapters,
        config,
        booking,
        kind=DRIVER_ASSIGNMENT,
        channel=channel,
        recipient=recipient.strip(),
        recipient_kind=RecipientKind.DRIVER,
    )


@dataclass
class Composed:
    """A rendered message, not yet saved, and the payment links its text carries.

    Save both together: each link row is how a payment is matched to the link
    the customer was sent.
    """

    message: Message
    links: list[OnlinePaymentLink] = field(default_factory=list)


def compose(
    session: Session,
    adapters: Adapters,
    config: BusinessConfig,
    booking: Booking,
    *,
    kind: str,
    channel: Channel,
    recipient: str,
    recipient_kind: RecipientKind,
) -> Composed:
    """Render one message into an unsaved `pending` row, ready to deliver.

    A render failure leaves it `failed` with the reason instead. A recipient
    that is too long, or a channel turned off, raises MessageError, so nothing
    is stored. Payment links are made only when the template uses them.
    """
    if len(recipient) > MAX_EMAIL:
        # No real address or number is this long; refuse rather than truncate.
        raise MessageError(f"the recipient is longer than {MAX_EMAIL} characters")
    check_channel(adapters, channel)
    business = session.get_one(Business, booking.business_id)
    # Keeps a row for each payment link the message carries, stored with it.
    links = LinkLog(adapters.payments)
    message = Message(
        # Set now, not on insert, so the email can carry it as its idempotency key.
        id=uuid.uuid4(),
        business_id=booking.business_id,
        booking_id=booking.id,
        channel=channel,
        recipient=recipient,
        recipient_kind=recipient_kind,
        type=kind,
        body="",
        status=MessageStatus.PENDING,
    )
    return Composed(message, render_into(message, config, business, booking, links))


def render_into(
    message: Message,
    config: BusinessConfig,
    business: Business,
    booking: Booking,
    links: LinkLog,
) -> list[OnlinePaymentLink]:
    """Render the message's template onto it and return the link rows its text made.

    Each link row names the message. A render failure marks the message
    `failed` with the reason.
    """
    try:
        subject, body = render_message(config, business, booking, message.type, links)
    except Exception as error:
        _record_failure(message, error)
    else:
        if message.channel == Channel.EMAIL:
            message.subject, message.body = subject, body
        else:
            message.body = f"{subject}\n{body}"
    for row in links.rows:
        row.message_id = message.id
    return links.rows


def deliver(adapters: Adapters, config: BusinessConfig, message: Message) -> None:
    """Send a composed message through its channel and record the outcome on it.

    A provider failure is recorded as `failed` with the reason and logged, not
    raised. A channel turned off since the message was composed raises
    MessageError. The caller saves the row.
    """
    check_channel(adapters, Channel(message.channel))
    try:
        result: SendResult
        if message.channel == Channel.EMAIL:
            result = adapters.email.send(
                EmailMessage(
                    to=message.recipient,
                    subject=message.subject or "",
                    body=message.body,
                    reply_to=config.profile.contact.email,
                    # A retry by the provider client, or of an approval, sends once.
                    idempotency_key=str(message.id),
                )
            )
        else:
            result = adapters.sms.send(SmsMessage(to=message.recipient, body=message.body))
    except Exception as error:
        _record_failure(message, error)
    else:
        message.status = MessageStatus.SENT
        message.provider_message_id = result.provider_message_id
        message.sent_at = datetime.now(UTC)


def check_channel(adapters: Adapters, channel: Channel) -> None:
    """Raise MessageError when the deployment has turned the channel off."""
    sender = adapters.email if channel == Channel.EMAIL else adapters.sms
    if isinstance(sender, Disabled):
        raise MessageError(f"{channel} is turned off for this deployment")


def _record_failure(message: Message, error: Exception) -> None:
    # Logged without the recipient or the text, which are customer data.
    logger.warning(
        "%s %s for booking %s failed: %s",
        message.channel,
        message.type,
        message.booking_id,
        type(error).__name__,
    )
    message.status = MessageStatus.FAILED
    message.error = str(error) or type(error).__name__


def _send(
    session: Session,
    adapters: Adapters,
    config: BusinessConfig,
    booking: Booking,
    *,
    kind: str,
    channel: Channel,
    recipient: str,
    recipient_kind: RecipientKind,
) -> Message:
    """Render, send and store one message in a session of its own.

    A render or provider failure is stored as `failed` with the reason and
    logged, not raised: the booking change that asked for the message has
    already happened, and the owner sees the failure beside the booking.
    """
    composed = compose(
        session,
        adapters,
        config,
        booking,
        kind=kind,
        channel=channel,
        recipient=recipient,
        recipient_kind=recipient_kind,
    )
    message = composed.message
    if message.status == MessageStatus.PENDING:
        deliver(adapters, config, message)
    # Not the caller's session: committing it would commit their pending
    # changes, and their rollback would erase the record of a message that left.
    with Session(session.get_bind(), expire_on_commit=False) as own:
        own.add(message)
        own.add_all(composed.links)
        own.commit()
        own.refresh(message)
    return message
