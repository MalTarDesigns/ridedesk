"""Endpoints for scheduled jobs. Cloud Scheduler calls them with a shared secret."""

import hmac
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel

from ridedesk.api.deps import AdaptersDep, SessionDep, SettingsDep
from ridedesk.reminders import create_due_reminders

logger = logging.getLogger(__name__)

JOB_SECRET_HEADER = "X-RideDesk-Job-Secret"  # noqa: S105  (a header name, not a secret)


def require_job_secret(
    settings: SettingsDep,
    given: Annotated[str | None, Header(alias=JOB_SECRET_HEADER)] = None,
) -> None:
    """401 without the header, 403 with a wrong one, 503 when no secret is set.

    Compared in constant time, so the response time does not leak how much of
    a guess was right. The secret is never logged or echoed.
    """
    expected = settings.job_secret.get_secret_value() if settings.job_secret else ""
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Scheduled jobs are not set up")
    if given is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing job secret")
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Wrong job secret")


router = APIRouter(prefix="/jobs", tags=["jobs"], dependencies=[Depends(require_job_secret)])

_GUARD_RESPONSES: dict[int | str, dict[str, str]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": f"No {JOB_SECRET_HEADER} header"},
    status.HTTP_403_FORBIDDEN: {"description": "Wrong job secret"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "RIDEDESK_JOB_SECRET is not set"},
}


class ReminderRunOut(BaseModel):
    created: int
    sent: int
    failed: int
    awaiting_approval: int
    not_sendable: int


@router.post("/reminders", response_model=ReminderRunOut, responses=_GUARD_RESPONSES)
def run_reminder_job(
    session: SessionDep, adapters: AdaptersDep, settings: SettingsDep
) -> ReminderRunOut:
    """Write reminders for rides inside each business's reminder window.

    Safe to call as often as the scheduler likes: a ride gets one reminder at most.
    """
    run = create_due_reminders(session, adapters, settings.verticals_dir, datetime.now(UTC))
    logger.info("reminder job: %s", run)
    return ReminderRunOut(**asdict(run))
