"""The approval gate: what the owner can do with an online request, and what it sends.

Only a `requested` booking can be approved or declined. Approval is the one
place a confirmation can leave for the customer, through `send_confirmation`,
and only once the booking is committed as confirmed. Declining sends nothing.
"""

import re
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.registry import Adapters
from ridedesk.assessment import assess_request
from ridedesk.availability import calendar_id, is_available
from ridedesk.config.schema import BusinessConfig
from ridedesk.models import Booking, BookingStatus, Business

PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class NotRequestedError(Exception):
    """The booking was already handled. Carries its current status."""

    def __init__(self, status: str) -> None:
        super().__init__(f"This booking is already {status}")
        self.status = status


class SlotTakenError(Exception):
    """The calendar is no longer free for the ride."""


def send_confirmation(session: Session, booking: Booking) -> None:
    """The single point where a confirmation leaves for the customer.

    S-11 wires this to `send_booking_confirmation(session, booking)`. Until
    then nothing is sent. Only `approve` calls it.
    """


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


def lock_business(session: Session, business_id: uuid.UUID) -> None:
    """Hold the business row until commit, so its approvals run one at a time.

    Two approvals for overlapping times would otherwise both find the calendar
    free and both confirm. Locking the business row serialises the re-check and
    the confirm per business, and leaves other businesses untouched.
    """
    session.execute(select(Business.id).where(Business.id == business_id).with_for_update())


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
    """Confirm the request, hold the calendar, and only then send the confirmation.

    With `edited_fields`, the owner's edit is checked, repriced and reflagged
    like a new request first. Without it, the quote and flags stay as the
    customer saw them. Raises NotRequestedError, FormError or SlotTakenError,
    each before anything changes.
    """
    _ensure_requested(booking)
    lock_business(session, booking.business_id)
    assessed = assess_request(
        edited_fields if edited_fields is not None else booking.fields,
        config,
        adapters.maps,
        timezone,
        now,
    )
    # A request does not hold the calendar, so the slot may have gone since.
    if not is_available(adapters.calendar, booking.business_id, assessed.window):
        raise SlotTakenError

    if edited_fields is not None:
        booking.fields = assessed.fields
        booking.pickup_at = assessed.pickup_at
        booking.quote = assessed.quote.model_dump(mode="json") if assessed.quote else None
        booking.quote_total = assessed.quote.total if assessed.quote else None
        booking.flags = [flag.model_dump() for flag in assessed.flags]
    calendar = calendar_id(booking.business_id)
    booking.calendar_event_id = adapters.calendar.add_event(
        calendar, *assessed.window, f"Booking {booking.id}"
    )
    booking.status = BookingStatus.CONFIRMED
    booking.approved_at = now
    booking.first_response_at = booking.first_response_at or now
    try:
        session.commit()
    except Exception:
        adapters.calendar.remove_event(calendar, booking.calendar_event_id)
        raise

    send_confirmation(session, booking)


def decline(session: Session, booking: Booking, now: datetime) -> None:
    """Decline the request. Nothing is sent and the calendar is not touched."""
    _ensure_requested(booking)
    booking.status = BookingStatus.DECLINED
    booking.first_response_at = booking.first_response_at or now
    session.commit()


class MessagePreview(BaseModel):
    subject: str
    body: str


def confirmation_preview(
    config: BusinessConfig, booking: Booking, timezone: str
) -> MessagePreview | None:
    """The `confirmation` template filled in for this booking, for the owner to read.

    A placeholder with no value stays as written, so the owner sees what is
    missing. S-11 replaces this with the template renderer that sends messages.
    """
    template = config.templates.get("confirmation")
    if template is None:
        return None
    values = _template_values(config, booking, timezone)

    def fill(text: str) -> str:
        return PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text).strip()

    return MessagePreview(subject=fill(template.subject), body=fill(template.body))


def _template_values(config: BusinessConfig, booking: Booking, timezone: str) -> dict[str, str]:
    fields = {key: str(value) for key, value in booking.fields.items() if value not in (None, "")}
    local = booking.pickup_at.astimezone(ZoneInfo(timezone))
    labels = {vehicle.key: vehicle.label for vehicle in config.vehicle_classes}
    values = {
        **fields,
        "business_name": config.profile.name,
        "pickup_at": local.strftime("%a, %b %-d at %-I:%M %p"),
        "pickup_time": local.strftime("%-I:%M %p"),
        "booking_number": str(booking.id)[:8].upper(),
        "payment_instructions": " ".join(
            f"{method.display_name}: {method.instructions}"
            for method in config.payment_methods
            if method.enabled
        ),
    }
    if "name" in fields:
        values["customer_name"] = fields["name"]
    if (vehicle := labels.get(fields.get("vehicle_class", ""))) is not None:
        values["vehicle_label"] = vehicle
    if booking.quote_total is not None:
        values["quote_total"] = f"{config.pricing.currency} {booking.quote_total:.2f}"
    return values
