"""The scheduled job endpoint and its shared-secret guard."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.api.v1.jobs import job_clock
from ridedesk.models import Business, Message
from tests.api_helpers import Api
from tests.test_reminders import add_booking

SECRET = "a-long-random-job-secret-for-the-suite"  # noqa: S105  (a test value, not a secret)
JOB = "/v1/jobs/reminders"


def with_secret(api: Api, secret: str | None = SECRET) -> None:
    settings = api.app.state.settings
    api.app.state.settings = settings.model_copy(
        update={"job_secret": SecretStr(secret) if secret is not None else None}
    )


def test_the_job_writes_reminders_and_returns_counts(api: Api) -> None:
    with_secret(api)
    # Years ahead of every other test's rides, so the counts are this test's own.
    now = datetime(2045, 3, 1, 12, tzinfo=UTC)
    api.app.dependency_overrides[job_clock] = lambda: now
    business_id = api.business(vertical="car_service")
    with Session(api.engine) as session:
        business = session.get_one(Business, business_id)
        booking_id = add_booking(session, business, now + timedelta(hours=3)).id

    response = api.client.post(JOB, headers={"X-RideDesk-Job-Secret": SECRET})

    assert response.status_code == 200
    counts = response.json()
    # Retiring can include other tests' finished rides; everything else is exact.
    assert {key: value for key, value in counts.items() if key != "retired"} == {
        "created": 1,
        "sent": 0,
        "failed": 0,
        "awaiting_approval": 1,
        "not_sendable": 0,
    }
    with Session(api.engine) as session:
        [reminder] = session.scalars(select(Message).where(Message.booking_id == booking_id))
        assert (reminder.type, reminder.status) == ("reminder", "pending")

    again = api.client.post(JOB, headers={"X-RideDesk-Job-Secret": SECRET})

    assert again.status_code == 200
    assert again.json()["created"] == 0


def test_no_header_is_401(api: Api) -> None:
    with_secret(api)

    response = api.client.post(JOB)

    assert response.status_code == 401
    assert response.json() == {"detail": "Missing job secret"}


@pytest.mark.parametrize("given", ["wrong", "", SECRET[:-1], SECRET + "x", SECRET.upper()])
def test_a_wrong_secret_is_403(api: Api, given: str) -> None:
    with_secret(api)

    response = api.client.post(JOB, headers={"X-RideDesk-Job-Secret": given})

    assert response.status_code == 403
    assert response.json() == {"detail": "Wrong job secret"}


@pytest.mark.parametrize("configured", [None, ""])
def test_without_a_configured_secret_the_job_never_runs(api: Api, configured: str | None) -> None:
    with_secret(api, configured)

    # A caller without the header learns nothing about the setup: still 401.
    assert api.client.post(JOB).status_code == 401
    # Not even an empty header matches an empty secret.
    for headers in ({"X-RideDesk-Job-Secret": ""}, {"X-RideDesk-Job-Secret": "x"}):
        response = api.client.post(JOB, headers=headers)
        assert response.status_code == 503


def test_the_secret_never_reaches_the_logs_or_responses(
    api: Api, caplog: pytest.LogCaptureFixture
) -> None:
    with_secret(api)
    wrong = f"guess-{uuid.uuid4().hex}"

    with caplog.at_level(logging.DEBUG):
        ok = api.client.post(JOB, headers={"X-RideDesk-Job-Secret": SECRET})
        refused = api.client.post(JOB, headers={"X-RideDesk-Job-Secret": wrong})

    assert ok.status_code == 200
    assert refused.status_code == 403
    assert "reminder job:" in caplog.text
    for value in (SECRET, wrong):
        assert value not in caplog.text
        assert value not in ok.text + refused.text
