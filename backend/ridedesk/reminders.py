"""Day-before reminders: a scheduled job writes them, the owner approves or skips them.

A reminder is a `messages` row of type `reminder`. The job writes it `pending`;
with `reminders.auto_send` on it is sent at once, otherwise it waits for the
owner. A unique index allows one reminder per booking, so a ride is never
reminded twice, however often or concurrently the job runs.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ridedesk.adapters.payments import PaymentProvider
from ridedesk.adapters.registry import Adapters
from ridedesk.config.errors import ConfigError
from ridedesk.config.loader import resolve_config
from ridedesk.config.schema import MAX_REMINDER_HOURS, BusinessConfig
from ridedesk.messages import (
    CUSTOMER_EMAIL,
    REMINDER,
    MessageError,
    check_channel,
    compose,
    deliver,
    render_into,
)
from ridedesk.models import (
    HOLDS_CALENDAR,
    Booking,
    Business,
    Channel,
    Message,
    MessageStatus,
    OnlinePaymentLink,
    RecipientKind,
)
from ridedesk.payments import LinkLog, deactivate_links

logger = logging.getLogger(__name__)

# Stored on a reminder the job skips because its ride was cancelled or has started.
NO_LONGER_COMING_UP = "the ride is no longer coming up"


class ReminderError(ValueError):
    """The reminder can no longer be approved or skipped."""


@dataclass
class ReminderRun:
    """What one run of the job did, for the scheduler's log. No customer data."""

    created: int = 0
    sent: int = 0
    failed: int = 0
    awaiting_approval: int = 0
    # Due, but with no customer email, email turned off, or a template that
    # would not render. Nothing is stored, so the next run tries again.
    not_sendable: int = 0
    # Pending reminders skipped because their ride was cancelled or has started.
    retired: int = 0


def _upcoming(now: datetime) -> list[ColumnElement[bool]]:
    """Rides still on the calendar and not yet started."""
    return [Booking.status.in_(HOLDS_CALENDAR), Booking.pickup_at > now]


def _not_reminded() -> ColumnElement[bool]:
    reminded = select(Message.id).where(Message.booking_id == Booking.id, Message.type == REMINDER)
    return ~reminded.exists()


def _has_reminder(session: Session, booking_id: uuid.UUID) -> bool:
    found = session.scalars(
        select(Message.id).where(Message.booking_id == booking_id, Message.type == REMINDER)
    ).first()
    return found is not None


def _coming_up(booking: Booking, now: datetime) -> bool:
    return booking.status in HOLDS_CALENDAR and booking.pickup_at > now


def create_due_reminders(
    session: Session,
    adapters: Adapters,
    verticals_dir: Path,
    now: datetime,
    *,
    business_id: uuid.UUID | None = None,
) -> ReminderRun:
    """Write a reminder for every ride due inside its business's reminder window.

    The window is `now < pickup_at <= now + reminders.hours_before`. Times are
    stored in UTC, so it is exact whatever the business timezone; that timezone
    is applied where the customer reads it, in the rendered pickup time. First,
    pending reminders whose ride is no longer coming up are retired.

    With `business_id`, both steps touch only that business's rides and
    reminders (the sample data uses this); without it, every business's.
    """
    run = ReminderRun()
    only: list[ColumnElement[bool]] = (
        [] if business_id is None else [Booking.business_id == business_id]
    )
    _retire_stale(session, adapters.payments, now, run, only)
    # Bounded by the longest window any business may set, so the scan does not
    # read every future ride.
    business_ids = session.scalars(
        select(Booking.business_id)
        .where(
            *_upcoming(now),
            Booking.pickup_at <= now + timedelta(hours=MAX_REMINDER_HOURS),
            _not_reminded(),
            *only,
        )
        .distinct()
    ).all()
    for due_business_id in business_ids:
        business = session.get_one(Business, due_business_id)
        try:
            config = resolve_config(session, business, verticals_dir)
        except ConfigError:
            # One broken config must not stop every other business's reminders.
            logger.warning(
                "reminders skipped for business %s: its config is invalid", due_business_id
            )
            continue
        if REMINDER not in config.templates:
            continue  # this vertical sends no reminders
        window_end = now + timedelta(hours=config.reminders.hours_before)
        due = session.scalars(
            select(Booking.id)
            .where(
                Booking.business_id == due_business_id,
                *_upcoming(now),
                Booking.pickup_at <= window_end,
                _not_reminded(),
            )
            .order_by(Booking.pickup_at)
        ).all()
        session.commit()  # end the read, so each ride is locked on its own
        for booking_id in due:
            _remind(session, adapters, config, booking_id, now, window_end, run)
    return run


def _retire_stale(
    session: Session,
    payments: PaymentProvider,
    now: datetime,
    run: ReminderRun,
    only: list[ColumnElement[bool]],
) -> None:
    """Skip pending reminders whose ride was cancelled or has started, and turn off their links."""
    stale = session.scalars(
        select(Message)
        .join(Booking, Booking.id == Message.booking_id)
        .where(
            Message.type == REMINDER,
            Message.status == MessageStatus.PENDING,
            or_(Booking.status.not_in(HOLDS_CALENDAR), Booking.pickup_at <= now),
            *only,
        )
        .with_for_update(of=Message, skip_locked=True)
    ).all()
    for message in stale:
        message.status = MessageStatus.SKIPPED
        message.error = NO_LONGER_COMING_UP
        deactivate_links(session, payments, business_id=message.business_id, message_id=message.id)
        run.retired += 1
    session.commit()


def _remind(
    session: Session,
    adapters: Adapters,
    config: BusinessConfig,
    booking_id: uuid.UUID,
    now: datetime,
    window_end: datetime,
    run: ReminderRun,
) -> None:
    # Lock the ride and read it again: the owner may have cancelled it, or
    # another run reminded it, since the scan. The lock holds until the claim.
    booking = session.scalars(
        select(Booking)
        .where(Booking.id == booking_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if (
        not _coming_up(booking, now)
        or booking.pickup_at > window_end
        or _has_reminder(session, booking.id)
    ):
        session.rollback()
        return
    recipient = str(booking.fields.get(CUSTOMER_EMAIL) or "").strip()
    try:
        if not recipient:
            raise MessageError("the booking has no customer email")
        composed = compose(
            session,
            adapters,
            config,
            booking,
            kind=REMINDER,
            channel=Channel.EMAIL,
            recipient=recipient,
            recipient_kind=RecipientKind.CUSTOMER,
        )
    except MessageError:
        session.rollback()
        run.not_sendable += 1
        return
    message = composed.message
    if message.status == MessageStatus.FAILED:
        # A template that will not render stores nothing, so a fixed one is
        # picked up by the next run.
        session.rollback()
        _retire_unsent_links(session, adapters.payments, composed.links)
        run.not_sendable += 1
        return
    # Claim the ride before sending anything: one row per ride, by unique index.
    try:
        with session.begin_nested():
            session.add(message)
            session.add_all(composed.links)
    except IntegrityError:
        # Another run reminded it (possible only without the lock above, kept as
        # the database's guarantee). Its text is never sent, so its links go.
        session.rollback()
        _retire_unsent_links(session, adapters.payments, composed.links)
        return
    session.commit()
    run.created += 1

    if config.reminders.auto_send:
        send_claimed(session, adapters, config, message.id, now)
    status = session.get_one(Message, message.id).status
    if status == MessageStatus.PENDING:
        run.awaiting_approval += 1
    elif status == MessageStatus.SENT:
        run.sent += 1
    else:
        run.failed += 1


def send_claimed(
    session: Session,
    adapters: Adapters,
    config: BusinessConfig,
    message_id: uuid.UUID,
    now: datetime,
) -> None:
    """Auto-send a claimed reminder, unless the owner skipped it or the ride went meanwhile.

    The reminder is locked first, so a skip and a send cannot both happen.
    """
    message = session.scalars(
        select(Message)
        .where(Message.id == message_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    booking = session.get_one(Booking, message.booking_id, populate_existing=True)
    if message.status != MessageStatus.PENDING or not _coming_up(booking, now):
        session.rollback()
        return
    try:
        deliver(adapters, config, message)
    except MessageError:
        # Email was turned off since the claim: the owner can still send it later.
        session.rollback()
        return
    session.commit()


def _retire_unsent_links(
    session: Session, payments: PaymentProvider, links: list[OnlinePaymentLink]
) -> None:
    """Store the links of text that will never be sent, then turn them off.

    Stored first, on their own commit, so a link the provider will not turn off
    now stays on record as active and `deactivate_links` can try it again.
    """
    if not links:
        return
    rows = [
        OnlinePaymentLink(
            business_id=link.business_id,
            booking_id=link.booking_id,
            method=link.method,
            provider_reference=link.provider_reference,
            amount=link.amount,
            currency=link.currency,
        )
        for link in links
    ]
    session.add_all(rows)
    session.commit()
    for row in rows:
        try:
            payments.deactivate_link(row.provider_reference)
        except Exception as error:
            # The reference and the error type only: no customer data.
            logger.warning(
                "turning off unsent payment link %s failed: %s",
                row.provider_reference,
                type(error).__name__,
            )
        else:
            row.active = False
    session.commit()


def pending_reminders(
    session: Session, business_id: uuid.UUID, now: datetime
) -> list[tuple[Message, datetime]]:
    """A business's reminders waiting for approval, with each ride's pickup time.

    Rides that were cancelled or have started are left out: there is nothing
    left to remind the customer of.
    """
    rows = session.execute(
        select(Message, Booking.pickup_at)
        .join(Booking, Booking.id == Message.booking_id)
        .where(
            Message.business_id == business_id,
            Message.type == REMINDER,
            Message.status == MessageStatus.PENDING,
            *_upcoming(now),
        )
        .order_by(Booking.pickup_at, Message.id)
    )
    return [(message, pickup_at) for message, pickup_at in rows]


def lock_reminder(
    session: Session, business_id: uuid.UUID, message_id: uuid.UUID
) -> Message | None:
    """A business's reminder, locked until the transaction ends, so two taps act once."""
    return session.scalars(
        select(Message)
        .where(
            Message.id == message_id,
            Message.business_id == business_id,
            Message.type == REMINDER,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()


def _check_still_pending(session: Session, message: Message, now: datetime) -> Booking:
    if message.status != MessageStatus.PENDING:
        raise ReminderError(f"This reminder is already {message.status}")
    booking = session.get_one(Booking, message.booking_id)
    if not _coming_up(booking, now):
        raise ReminderError("This ride is no longer coming up")
    return booking


def approve_reminder(
    session: Session, adapters: Adapters, config: BusinessConfig, message: Message, now: datetime
) -> Message:
    """Render the reminder again, send it and store the outcome, `sent` or `failed`.

    Rendering again sends the current wording and payment lines, not those of
    when the job wrote it. The message keeps its id, which is the email's
    idempotency key, so a retried approval still sends once.
    """
    booking = _check_still_pending(session, message, now)
    # Before touching any link: a channel turned off refuses the approval as is.
    check_channel(adapters, Channel(message.channel))
    business = session.get_one(Business, booking.business_id)
    # The old text's links are replaced by the new text's.
    deactivate_links(
        session, adapters.payments, business_id=message.business_id, message_id=message.id
    )
    session.add_all(render_into(message, config, business, booking, LinkLog(adapters.payments)))
    if message.status == MessageStatus.PENDING:
        deliver(adapters, config, message)
    session.commit()
    return message


def skip_reminder(
    session: Session, payments: PaymentProvider, message: Message, now: datetime
) -> Message:
    """Mark a pending reminder as not to be sent, and turn off its payment links.

    The ride gets no other reminder.
    """
    _check_still_pending(session, message, now)
    message.status = MessageStatus.SKIPPED
    deactivate_links(session, payments, business_id=message.business_id, message_id=message.id)
    session.commit()
    return message
