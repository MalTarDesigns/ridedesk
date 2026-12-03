import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from ridedesk.api.deps import SessionDep
from ridedesk.auth import OwnedBusinessIdDep
from ridedesk.models import Booking, Channel, Message, MessageStatus, RecipientKind

router = APIRouter(tags=["messages"])


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking_id: uuid.UUID
    channel: Channel
    recipient: str
    recipient_kind: RecipientKind
    # The template key, for example "confirmation".
    type: str
    # Null for SMS, whose body holds the subject and body joined.
    subject: str | None
    body: str
    status: MessageStatus
    provider_message_id: str | None
    sent_at: datetime | None
    error: str | None
    created_at: datetime


@router.get(
    "/businesses/{business_id}/bookings/{booking_id}/messages",
    response_model=list[MessageOut],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
        status.HTTP_404_NOT_FOUND: {"description": "No such booking for this owner"},
    },
)
def list_booking_messages(
    business_id: OwnedBusinessIdDep, booking_id: uuid.UUID, session: SessionDep
) -> list[MessageOut]:
    """Every email and SMS sent about a booking, sent or failed, newest first."""
    booking = session.get(Booking, booking_id)
    # Scoped by business too, so a booking id from another tenant is simply not found.
    if booking is None or booking.business_id != business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such booking")
    rows = session.scalars(
        select(Message)
        .where(Message.business_id == business_id, Message.booking_id == booking_id)
        .order_by(Message.created_at.desc(), Message.id)
    )
    return [MessageOut.model_validate(row) for row in rows]
