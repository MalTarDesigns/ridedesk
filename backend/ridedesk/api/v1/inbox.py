"""The owner's inbox of online requests, and the approve and decline actions."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from ridedesk.api.deps import AdaptersDep, BusinessDep, ConfigDep, SessionDep, unprocessable
from ridedesk.api.v1.bookings import (
    BookingOut,
    ConfirmationResult,
    JsonScalar,
    booking_out,
    inactive_driver_ids,
    send_confirmation_email,
)
from ridedesk.auth import OwnedBusinessIdDep
from ridedesk.booking_form import FormError
from ridedesk.inbox import (
    MessagePreview,
    NotRequestedError,
    SlotTakenError,
    approve,
    booking_for_update,
    confirmation_already_sent,
    confirmation_preview,
    decline,
)
from ridedesk.models import Booking, BookingStatus
from ridedesk.payments import deactivate_links
from ridedesk.suggestions import AiSuggestion

router = APIRouter(tags=["inbox"])

OWNER_ONLY: dict[int | str, dict[str, Any]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
    status.HTTP_404_NOT_FOUND: {"description": "No such booking for this owner"},
}
ACTION_RESPONSES: dict[int | str, dict[str, Any]] = {
    **OWNER_ONLY,
    status.HTTP_409_CONFLICT: {
        "description": "The booking was already handled, or its time is no longer free"
    },
}


class InboxItem(BookingOut):
    # The confirmation the customer gets on approval, filled in for this booking.
    confirmation: MessagePreview | None
    # A draft reply and suggested flags for an unusual request. Never sent or applied.
    ai_suggestion: AiSuggestion | None


class BookingApproved(BookingOut):
    # The customer's confirmation, sent after the approval was saved. A send
    # that fails does not undo the approval; `problem` says why it did not go.
    confirmation: ConfirmationResult


# Fixed text, like the phone booking's, for an approval whose confirmation exists already.
ALREADY_SENT = "a confirmation for this booking was already sent"


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The owner's edit, the whole form again. Without it the request is approved as sent.
    fields: dict[str, JsonScalar] | None = None


@router.get("/businesses/{business_id}/inbox", response_model=list[InboxItem], responses=OWNER_ONLY)
def list_inbox(
    business_id: OwnedBusinessIdDep,
    config: ConfigDep,
    session: SessionDep,
) -> list[InboxItem]:
    """Requests waiting for the owner, soonest pickup first.

    The dashboard edits a request with the form from `GET .../booking-form`.
    """
    rows = session.scalars(
        select(Booking)
        .where(Booking.business_id == business_id, Booking.status == BookingStatus.REQUESTED)
        .order_by(Booking.pickup_at, Booking.id)
    )
    inactive = inactive_driver_ids(session, business_id)
    now = datetime.now(UTC)
    return [
        InboxItem.model_validate(
            {
                **booking_out(row, config, now, inactive).model_dump(),
                "confirmation": confirmation_preview(session, config, row),
                "ai_suggestion": row.ai_suggestion,
            }
        )
        for row in rows
    ]


def _owned_booking(session: SessionDep, business_id: uuid.UUID, booking_id: uuid.UUID) -> Booking:
    booking = booking_for_update(session, business_id, booking_id)
    if booking is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such booking")
    return booking


@router.post(
    "/businesses/{business_id}/bookings/{booking_id}/approve",
    response_model=BookingApproved,
    responses={
        **ACTION_RESPONSES,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "An edited field does not fit the form, or the pickup has passed"
        },
    },
)
def approve_booking(
    business_id: OwnedBusinessIdDep,
    booking_id: uuid.UUID,
    business: BusinessDep,
    config: ConfigDep,
    adapters: AdaptersDep,
    session: SessionDep,
    body: Annotated[ApproveBody | None, Body()] = None,
) -> BookingApproved:
    """Confirm a request, optionally with the owner's edits, hold its time, then
    email the customer's confirmation.

    This is the only action that lets a message about a request go to the
    customer, and it sends at most one confirmation per booking.
    """
    booking = _owned_booking(session, business_id, booking_id)
    try:
        approve(
            session,
            booking,
            config,
            adapters,
            business.timezone,
            datetime.now(UTC),
            body.fields if body else None,
        )
    except NotRequestedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except SlotTakenError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "That time is no longer available") from error
    except FormError as error:
        raise unprocessable(
            [(("body", "fields", key), message) for key, message in error.problems]
        ) from error

    # Only after the commit: the message row refers to the confirmed booking.
    if confirmation_already_sent(session, booking):
        confirmation = ConfirmationResult(sent=False, problem=ALREADY_SENT)
    else:
        confirmation = send_confirmation_email(session, adapters, config, booking)
    approved = booking_out(booking, config, datetime.now(UTC))
    return BookingApproved.model_validate({**approved.model_dump(), "confirmation": confirmation})


@router.post(
    "/businesses/{business_id}/bookings/{booking_id}/decline",
    response_model=BookingOut,
    responses=ACTION_RESPONSES,
)
def decline_booking(
    business_id: OwnedBusinessIdDep,
    booking_id: uuid.UUID,
    config: ConfigDep,
    session: SessionDep,
    adapters: AdaptersDep,
) -> BookingOut:
    """Decline a request. Nothing is sent to the customer, and its payment links are turned off."""
    booking = _owned_booking(session, business_id, booking_id)
    try:
        decline(session, booking, datetime.now(UTC))
    except NotRequestedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    deactivate_links(session, adapters.payments, business_id=business_id, booking_id=booking.id)
    session.commit()
    return booking_out(booking, config, datetime.now(UTC))
