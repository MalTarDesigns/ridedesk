"""The owner's weekly report endpoint and its optional AI summary (S-15.AC-1 to AC-3)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.llm import LlmError, MockLlm
from ridedesk.api.v1.reports import get_now
from ridedesk.models import AiCall, Business
from ridedesk.reports import current_week, week_label
from tests.api_helpers import TIMEZONE, Api, local_noon
from tests.test_bookings_api import book
from tests.test_inbox_api import act, request_booking
from tests.test_reports import ride, seed_week

NOW = datetime(2026, 12, 2, 15, tzinfo=UTC)  # a Wednesday in 2026-W49


@pytest.fixture
def llm(api: Api) -> Iterator[MockLlm]:
    api.app.dependency_overrides[get_now] = lambda: NOW
    mock: MockLlm = api.app.state.adapters.llm
    yield mock
    api.app.dependency_overrides.clear()


def seeded_owner(api: Api) -> uuid.UUID:
    """A logged-in owner whose business has the seeded week 2026-W49."""
    with Session(api.engine) as session:
        business_id = seed_week(session).id
    api.log_in_as_owner(business_id)
    return business_id


def report(api: Api, business_id: uuid.UUID, week: str | None = None) -> Any:
    params = {"week": week} if week else {}
    return api.client.get(f"/v1/businesses/{business_id}/reports/weekly", params=params)


def summarise(api: Api, business_id: uuid.UUID, week: str = "2026-W49") -> Any:
    return api.client.post(
        f"/v1/businesses/{business_id}/reports/weekly/summary", params={"week": week}
    )


def calls(api: Api, business_id: uuid.UUID) -> list[AiCall]:
    with Session(api.engine) as session:
        return list(session.scalars(select(AiCall).where(AiCall.business_id == business_id)))


def test_the_report_needs_the_owner(api: Api, llm: MockLlm) -> None:
    with Session(api.engine) as session:
        business_id = seed_week(session).id

    assert report(api, business_id, "2026-W49").status_code == 401
    assert summarise(api, business_id).status_code == 401
    assert llm.calls == []


def test_an_owner_cannot_read_another_business_report(api: Api, llm: MockLlm) -> None:
    seeded_owner(api)
    with Session(api.engine) as session:
        other = seed_week(session).id

    assert report(api, other, "2026-W49").status_code == 404
    assert summarise(api, other).status_code == 404
    assert llm.calls == []


def test_the_owner_reads_the_week_he_asks_for(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)

    response = report(api, business_id, "2026-W49")

    assert response.status_code == 200
    body = response.json()
    assert body["week"] == "2026-W49"
    assert body["bookings"]["total"] == 5
    assert body["revenue"] == {"estimated": "605.50", "unpriced_bookings": 1}
    assert body["collected"]["total"] == "505.50"
    assert body["response_time"]["average_seconds"] == 1200
    # The report never waits on the model.
    assert llm.calls == []


def test_without_a_week_the_report_is_for_this_local_week(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)

    body = report(api, business_id).json()

    assert (body["week"], body["starts_on"], body["ends_on"]) == (
        "2026-W49",
        "2026-11-30",
        "2026-12-06",
    )
    assert body["bookings"]["total"] == 5


@pytest.mark.parametrize("week", ["2026-49", "2026-W54", "W49", "0001-W01", "9999-W52"])
def test_a_bad_week_is_a_422_on_week(api: Api, llm: MockLlm, week: str) -> None:
    business_id = seeded_owner(api)

    response = report(api, business_id, week)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "week"]


def test_a_faithful_summary_is_returned_and_logged(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)
    text = (
        "A busy week: 5 bookings worth an estimated 605.50 USD, and 505.50 collected. "
        "Tuesday 2026-12-01 was the busiest day with 3 rides."
    )
    llm.queue({"summary": text})

    response = summarise(api, business_id)

    assert response.status_code == 200
    assert response.json() == {"week": "2026-W49", "summary": text, "fallback": False}
    [call] = calls(api, business_id)
    assert (call.purpose, call.status) == ("weekly_summary", "ok")


def test_the_model_sees_numbers_only_never_customer_text(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)
    llm.queue({"summary": "5 bookings."})

    summarise(api, business_id)

    system, user = llm.calls[-1]
    for customer_text in ["Ana Ruiz", "10 Main St"]:
        assert customer_text not in system + user
    assert '"estimated": "605.50"' in user


def test_a_summary_with_an_invented_number_is_dropped(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)
    llm.queue({"summary": "7 bookings this week, up 40 percent."})

    response = summarise(api, business_id)

    assert response.json() == {"week": "2026-W49", "summary": None, "fallback": True}
    assert len(calls(api, business_id)) == 1


@pytest.mark.parametrize(
    "reply",
    [LlmError("timed out", status="timeout", model="mock"), "not json", {"summary": "  "}],
)
def test_the_summary_falls_back_when_the_call_fails(api: Api, llm: MockLlm, reply: Any) -> None:
    business_id = seeded_owner(api)
    llm.queue(reply)

    response = summarise(api, business_id)

    assert response.status_code == 200
    assert response.json() == {"week": "2026-W49", "summary": None, "fallback": True}
    assert len(calls(api, business_id)) == 1
    # The report itself is untouched by the failure.
    assert report(api, business_id, "2026-W49").json()["bookings"]["total"] == 5


def test_response_time_counts_approved_online_requests_and_never_phone_bookings(
    api: Api,
) -> None:
    """Through the real flows: S-8's approval answers an online request; an S-6
    phone booking is approved as it is entered and has no response time."""
    business_id = api.business()
    online = request_booking(api, business_id)  # a customer, before the owner logs in
    api.log_in_as_owner(business_id)
    assert act(api, business_id, online, "approve").status_code == 200
    phone = book(api, business_id, source="phone", pickup_at=local_noon(31))
    assert phone.status_code == 201, phone.text
    bookings = {str(booking.id): booking for booking in api.bookings(business_id)}
    entered_by_phone = bookings[phone.json()["id"]]
    assert entered_by_phone.approved_at is not None
    assert entered_by_phone.first_response_at is None
    approved = bookings[online]
    assert approved.first_response_at is not None
    assert approved.first_response_at == approved.approved_at
    waited = (approved.first_response_at - approved.created_at).total_seconds()

    week = week_label(current_week(approved.created_at, TIMEZONE))
    body = report(api, business_id, week).json()

    assert body["response_time"] == {
        "average_seconds": round(waited),
        "answered": 1,
        "unanswered": 0,
    }


def test_the_same_week_reuses_its_last_summary_without_a_new_call(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)
    llm.queue({"summary": "5 bookings this week."})

    first = summarise(api, business_id).json()
    again = summarise(api, business_id).json()

    assert (
        again
        == first
        == {"week": "2026-W49", "summary": "5 bookings this week.", "fallback": False}
    )
    assert len(llm.calls) == 1
    assert len(calls(api, business_id)) == 1


def test_a_changed_report_gets_a_new_summary(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)
    llm.queue({"summary": "5 bookings this week."})
    llm.queue({"summary": "6 bookings this week."})
    summarise(api, business_id)

    with Session(api.engine) as session:
        owner = session.get_one(Business, business_id)
        ride(session, owner, "2026-12-03T09:00", created="2026-12-02T09:00")
        session.commit()
    response = summarise(api, business_id)

    assert response.json()["summary"] == "6 bookings this week."
    assert len(llm.calls) == 2


def test_a_dropped_summary_is_not_reused(api: Api, llm: MockLlm) -> None:
    business_id = seeded_owner(api)
    llm.queue({"summary": "7 bookings this week."})
    llm.queue({"summary": "5 bookings this week."})

    assert summarise(api, business_id).json()["fallback"] is True
    assert summarise(api, business_id).json()["summary"] == "5 bookings this week."
    assert len(llm.calls) == 2
