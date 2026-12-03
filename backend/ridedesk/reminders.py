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

from sqlalchemy import ColumnElement, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ridedesk.adapters.registry import Adapters
from ridedesk.config.errors import ConfigError
from ridedesk.config.loader import resolve_config
from ridedesk.config.schema import BusinessConfig
from ridedesk.messages import CUSTOMER_EMAIL, REMINDER, MessageError, compose, deliver
from ridedesk.models import (
    HOLDS_CALENDAR,
    Booking,
    Business,
    Channel,
    Message,
    MessageStatus,
    RecipientKind,
)

logger = logging.getLogger(__name__)


class ReminderError(ValueError):
    """The reminder can no longer be approved or skipped."""


@dataclass
class ReminderRun:
    """What one run of the job did, for the scheduler's log. No customer data."""

    created: int = 0
    sent: int = 0
    failed: int = 0
    awaiting_approval: int = 0
    # Due, but with no customer email or with email turned off. Nothing is
    # stored, so the next run tries again once that is fixed.
    not_sendable: int = 0


def _upcoming(now: datetime) -> list[ColumnElement[bool]]:
    """Rides still on the calendar and not yet started."""
    return [Booking.status.in_(HOLDS_CALENDAR), Booking.pickup_at > now]


def _not_reminded() -> ColumnElement[bool]:
    reminded = select(Message.id).where(Message.booking_id == Booking.id, Message.type == REMINDER)
    return ~reminded.exists()


def create_due_reminders(
    session: Session, adapters: Adapters, verticals_dir: Path, now: datetime
) -> ReminderRun:
    """Write a reminder for every ride due inside its business's reminder window.

    The window is `now < pickup_at <= now + reminders.hours_before`. Times are
    stored in UTC, so it is exact whatever the business timezone; that timezone
    is applied where the customer reads it, in the rendered pickup time.
    """
    run = ReminderRun()
    business_ids = session.scalars(
        select(Booking.business_id).where(*_upcoming(now), _not_reminded()).distinct()
    ).all()
    for business_id in business_ids:
        business = session.get_one(Business, business_id)
        try:
            config = resolve_config(session, business, verticals_dir)
        except ConfigError:
            # One broken config must not stop every other business's reminders.
            logger.warning("reminders skipped for business %s: its config is invalid", business_id)
            continue
        if REMINDER not in config.templates:
            continue  # this vertical sends no reminders
        due = session.scalars(
            select(Booking)
            .where(
                Booking.business_id == business_id,
                *_upcoming(now),
                Booking.pickup_at <= now + timedelta(hours=config.reminders.hours_before),
                _not_reminded(),
            )
            .order_by(Booking.pickup_at)
        ).all()
        for booking in due:
            _remind(session, adapters, config, booking, run)
    return run


def _remind(
    session: Session,
    adapters: Adapters,
    config: BusinessConfig,
    booking: Booking,
    run: ReminderRun,
) -> None:
    recipient = str(booking.fields.get(CUSTOMER_EMAIL) or "").strip()
    if not recipient:
        run.not_sendable += 1
        return
    try:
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
        run.not_sendable += 1
        return
    message = composed.message
    # Claim the ride before sending anything: a concurrent run that reaches the
    # same booking hits the unique index here, so only one run ever sends.
    try:
        with session.begin_nested():
            session.add(message)
            session.add_all(composed.links)
    except IntegrityError:
        # Another run reminds this ride. A payment link this run's text made is
        # never sent, so it is switched off rather than left payable.
        for link in composed.links:
            adapters.payments.deactivate_link(link.provider_reference)
        return
    session.commit()
    run.created += 1

    if message.status == MessageStatus.PENDING and config.reminders.auto_send:
        deliver(adapters, config, message)
        session.commit()
    if message.status == MessageStatus.PENDING:
        run.awaiting_approval += 1
    elif message.status == MessageStatus.SENT:
        run.sent += 1
    else:
        run.failed += 1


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
    ).first()


def _check_still_pending(session: Session, message: Message, now: datetime) -> None:
    if message.status != MessageStatus.PENDING:
        raise ReminderError(f"This reminder is already {message.status}")
    booking = session.get_one(Booking, message.booking_id)
    if booking.status not in HOLDS_CALENDAR or booking.pickup_at <= now:
        raise ReminderError("This ride is no longer coming up")


def approve_reminder(
    session: Session, adapters: Adapters, config: BusinessConfig, message: Message, now: datetime
) -> Message:
    """Send a pending reminder and store the outcome, `sent` or `failed`."""
    _check_still_pending(session, message, now)
    deliver(adapters, config, message)
    session.commit()
    return message


def skip_reminder(session: Session, message: Message, now: datetime) -> Message:
    """Mark a pending reminder as not to be sent. The ride still gets no other one."""
    _check_still_pending(session, message, now)
    message.status = MessageStatus.SKIPPED
    session.commit()
    return message
