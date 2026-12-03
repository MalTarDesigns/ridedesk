"""The approval gate: what the owner can do with an online request.

Only a `requested` booking can be approved or declined. Approval confirms the
booking and holds its time; the API then sends the customer's confirmation,
after the commit, and that is the only way a message about a request leaves
before the owner has said yes. Declining sends nothing.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.registry import Adapters
from ridedesk.assessment import assess_request
from ridedesk.availability import calendar_id, hold_window, is_available, lock_business
from ridedesk.config.schema import BusinessConfig
from ridedesk.messages import CONFIRMATION, render_message
from ridedesk.models import Booking, BookingStatus, Business, Message
from ridedesk.templates import TemplateError


class NotRequestedError(Exception):
    """The booking was already handled. Carries its current status."""

    def __init__(self, status: str) -> None:
        super().__init__(f"This booking is already {status}")
        self.status = status


class SlotTakenError(Exception):
    """The calendar is no longer free for the ride."""


def booking_for_update(
    session: Session, business_id: uuid.UUID, booking_id: uuid.UUID
) -> Booking | None:
    """The business's booking, locked until commit so two taps cannot both act on it."""
    query = (
        select(Booking)
        .where(Booking.id == booking_id, Booking.business_id == business_id)
        .with_for_update()
    )
    return session.scalars(query).one_or_none()


def _ensure_requested(booking: Booking) -> None:
    if booking.status != BookingStatus.REQUESTED:
        raise NotRequestedError(booking.status)


def approve(
    session: Session,
    booking: Booking,
    config: BusinessConfig,
    adapters: Adapters,
    timezone: str,
    now: datetime,
    edited_fields: dict[str, Any] | None = None,
) -> None:
    """Confirm the request and hold its time, then commit. Sends nothing itself.

    With `edited_fields`, the owner's edit is checked, repriced and reflagged
    like a new request first. Without it, the quote and flags stay as the
    customer saw them. Either way the ride window is worked out again and
    stored, so a request saved while the maps service was down gets its real
    length now. Raises NotRequestedError, FormError or SlotTakenError, each
    before anything changes.
    """
    _ensure_requested(booking)
    # A request does not hold the calendar, so the slot may have gone since.
    # The business lock makes the re-check and the confirm one step, so two
    # approvals for one slot cannot both see it free.
    lock_business(session, booking.business_id)
    assessed = assess_request(
        edited_fields if edited_fields is not None else booking.fields,
        config,
        adapters.maps,
        timezone,
        now,
    )
    if not is_available(adapters.calendar, booking.business_id, assessed.window):
        raise SlotTakenError

    if edited_fields is not None:
        booking.fields = assessed.fields
        booking.quote = assessed.quote.model_dump(mode="json") if assessed.quote else None
        booking.quote_total = assessed.quote.total if assessed.quote else None
        booking.flags = [flag.model_dump() for flag in assessed.flags]
    hold_window(booking, assessed.window)
    calendar = calendar_id(booking.business_id)
    # A provider that keeps no events of its own (the database calendar) returns "".
    event_id = adapters.calendar.add_event(calendar, *assessed.window, f"Booking {booking.id}")
    booking.calendar_event_id = event_id or None
    booking.status = BookingStatus.CONFIRMED
    booking.approved_at = now
    booking.first_response_at = booking.first_response_at or now
    try:
        session.commit()
    except Exception:
        if event_id:
            adapters.calendar.remove_event(calendar, event_id)
        raise


def decline(session: Session, booking: Booking, now: datetime) -> None:
    """Decline the request. Nothing is sent and the calendar is not touched."""
    _ensure_requested(booking)
    booking.status = BookingStatus.DECLINED
    booking.first_response_at = booking.first_response_at or now
    session.commit()


def confirmation_already_sent(session: Session, booking: Booking) -> bool:
    """Whether the booking has a confirmation row, sent or failed, so it never goes twice."""
    query = select(Message.id).where(
        Message.business_id == booking.business_id,
        Message.booking_id == booking.id,
        Message.type == CONFIRMATION,
    )
    return session.scalars(query.limit(1)).first() is not None


class MessagePreview(BaseModel):
    subject: str
    body: str


def confirmation_preview(
    session: Session, config: BusinessConfig, booking: Booking
) -> MessagePreview | None:
    """The confirmation exactly as approval would send it, or None without a template."""
    try:
        subject, body = render_message(
            config, session.get_one(Business, booking.business_id), booking, CONFIRMATION
        )
    except TemplateError:
        return None
    return MessagePreview(subject=subject, body=body)
