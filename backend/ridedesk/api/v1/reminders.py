"""The owner's queue of reminders waiting for approval."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from ridedesk.api.deps import AdaptersDep, ConfigDep, SessionDep
from ridedesk.api.v1.messages import MessageOut
from ridedesk.auth import OwnedBusinessIdDep
from ridedesk.messages import MessageError
from ridedesk.models import Message
from ridedesk.reminders import (
    ReminderError,
    approve_reminder,
    lock_reminder,
    pending_reminders,
    skip_reminder,
)

router = APIRouter(prefix="/businesses/{business_id}/reminders", tags=["reminders"])


class ReminderOut(BaseModel):
    # The reminder's message id, used to approve or skip it.
    id: uuid.UUID
    booking_id: uuid.UUID
    pickup_at: datetime
    recipient: str
    subject: str | None
    body: str
    created_at: datetime


_ACTION_RESPONSES: dict[int | str, dict[str, str]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
    status.HTTP_404_NOT_FOUND: {"description": "No such reminder for this owner"},
    status.HTTP_409_CONFLICT: {
        "description": "Already sent or skipped, the ride is no longer coming up, "
        "or email is turned off"
    },
}


@router.get(
    "",
    response_model=list[ReminderOut],
    responses={status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"}},
)
def list_pending_reminders(
    business_id: OwnedBusinessIdDep, session: SessionDep
) -> list[ReminderOut]:
    """Reminders waiting for approval, for rides still coming up, soonest first."""
    return [
        ReminderOut(
            id=message.id,
            booking_id=message.booking_id,
            pickup_at=pickup_at,
            recipient=message.recipient,
            subject=message.subject,
            body=message.body,
            created_at=message.created_at,
        )
        for message, pickup_at in pending_reminders(session, business_id, datetime.now(UTC))
    ]


def _locked(session: SessionDep, business_id: uuid.UUID, reminder_id: uuid.UUID) -> Message:
    message = lock_reminder(session, business_id, reminder_id)
    if message is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such reminder")
    return message


@router.post("/{reminder_id}/approve", response_model=MessageOut, responses=_ACTION_RESPONSES)
def approve(
    business_id: OwnedBusinessIdDep,
    reminder_id: uuid.UUID,
    session: SessionDep,
    adapters: AdaptersDep,
    config: ConfigDep,
) -> MessageOut:
    """Send the reminder now. A provider failure comes back as `failed`, with the reason."""
    message = _locked(session, business_id, reminder_id)
    try:
        approve_reminder(session, adapters, config, message, datetime.now(UTC))
    except (ReminderError, MessageError) as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    return MessageOut.model_validate(message)


@router.post("/{reminder_id}/skip", response_model=MessageOut, responses=_ACTION_RESPONSES)
def skip(
    business_id: OwnedBusinessIdDep,
    reminder_id: uuid.UUID,
    session: SessionDep,
    adapters: AdaptersDep,
) -> MessageOut:
    """Do not send this reminder. The ride gets no other one."""
    message = _locked(session, business_id, reminder_id)
    try:
        skip_reminder(session, adapters.payments, message, datetime.now(UTC))
    except ReminderError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    return MessageOut.model_validate(message)
