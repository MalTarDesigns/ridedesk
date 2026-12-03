"""The owner's inbox of online requests, and the approve and decline actions."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from ridedesk.api.deps import AdaptersDep, BusinessDep, ConfigDep, SessionDep, unprocessable
from ridedesk.api.v1.bookings import BookingOut, JsonScalar
from ridedesk.auth import OwnedBusinessIdDep
from ridedesk.booking_form import FormError
from ridedesk.config.schema import FormField
from ridedesk.inbox import (
    MessagePreview,
    NotRequestedError,
    SlotTakenError,
    approve,
    booking_for_update,
    confirmation_preview,
    decline,
)
from ridedesk.models import Booking, BookingStatus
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


class Inbox(BaseModel):
    # The business's booking form, so the owner can edit a request field by field.
    form_fields: list[FormField]
    requests: list[InboxItem]


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The owner's edit, the whole form again. Without it the request is approved as sent.
    fields: dict[str, JsonScalar] | None = None


@router.get("/businesses/{business_id}/inbox", response_model=Inbox, responses=OWNER_ONLY)
def list_inbox(
    business_id: OwnedBusinessIdDep,
    business: BusinessDep,
    config: ConfigDep,
    session: SessionDep,
) -> Inbox:
    """Requests waiting for the owner, soonest pickup first, and the form to edit them."""
    rows = session.scalars(
        select(Booking)
        .where(Booking.business_id == business_id, Booking.status == BookingStatus.REQUESTED)
        .order_by(Booking.pickup_at, Booking.id)
    )
    requests = [
        InboxItem.model_validate(
            {
                **BookingOut.model_validate(row).model_dump(),
                "confirmation": confirmation_preview(config, row, business.timezone),
                "ai_suggestion": row.ai_suggestion,
            }
        )
        for row in rows
    ]
    return Inbox(form_fields=config.form_fields, requests=requests)


def _owned_booking(session: SessionDep, business_id: uuid.UUID, booking_id: uuid.UUID) -> Booking:
    booking = booking_for_update(session, business_id, booking_id)
    if booking is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such booking")
    return booking


@router.post(
    "/businesses/{business_id}/bookings/{booking_id}/approve",
    response_model=BookingOut,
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
) -> BookingOut:
    """Confirm a request, optionally with the owner's edits, and hold its time.

    This is the only action that lets a confirmation go to the customer.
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
    return BookingOut.model_validate(booking)


@router.post(
    "/businesses/{business_id}/bookings/{booking_id}/decline",
    response_model=BookingOut,
    responses=ACTION_RESPONSES,
)
def decline_booking(
    business_id: OwnedBusinessIdDep, booking_id: uuid.UUID, session: SessionDep
) -> BookingOut:
    """Decline a request. Nothing is sent to the customer."""
    booking = _owned_booking(session, business_id, booking_id)
    try:
        decline(session, booking, datetime.now(UTC))
    except NotRequestedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    return BookingOut.model_validate(booking)
