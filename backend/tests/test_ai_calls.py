import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ridedesk.adapters.llm import LlmError, MockLlm
from ridedesk.ai_calls import complete_logged, cost_usd
from ridedesk.models import AiCall, Business
from tests.test_llm_google import gemini, response


class Pickup(BaseModel):
    pickup: str


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as db:
        yield db
        db.rollback()
    engine.dispose()


@pytest.fixture
def business(session: Session) -> Business:
    business = Business(
        slug=f"test-{uuid.uuid4().hex[:8]}",
        name="Test Rides",
        timezone="America/New_York",
        vertical="test_vertical",
    )
    session.add(business)
    session.flush()
    return business


def logged(session: Session, business: Business) -> list[AiCall]:
    session.flush()
    return list(session.scalars(select(AiCall).where(AiCall.business_id == business.id)))


def test_cost_is_priced_per_million_tokens() -> None:
    assert cost_usd("claude-sonnet-5-5", 1_000_000, 100_000) == Decimal("3.00")
    assert cost_usd("claude-sonnet-5-5", 1200, 300) == Decimal("0.0054")


def test_gemini_is_priced_at_its_paid_list_price() -> None:
    assert cost_usd("gemini-3.5-flash-lite", 1_000_000, 100_000) == Decimal("0.55")
    assert cost_usd("gemini-3.8-flash", 1_000_000, 100_000) == Decimal("2.25")


def test_a_gemini_call_is_logged_with_its_model_tokens_and_cost(
    session: Session, business: Business
) -> None:
    llm, _ = gemini(response('{"pickup": "JFK"}', thoughts=20))

    complete_logged(session, business.id, "intake_parse", llm, "Extract.", "JFK", Pickup)

    [call] = logged(session, business)
    assert call.status == "ok"
    assert call.model == "gemini-3.5-flash-lite"
    assert (call.input_tokens, call.output_tokens) == (120, 50)  # thinking counts as output
    assert call.cost_usd == Decimal("0.000161")  # 120 x 0.30 + 50 x 2.50, per million


def test_a_failed_gemini_call_still_logs_its_tokens_and_cost(
    session: Session, business: Business
) -> None:
    llm, _ = gemini(response('{"pickup": "JF', finish_reason="MAX_TOKENS"))

    with pytest.raises(LlmError):
        complete_logged(session, business.id, "intake_parse", llm, "Extract.", "JFK", Pickup)

    [call] = logged(session, business)
    assert call.status == "truncated"
    assert (call.input_tokens, call.output_tokens) == (120, 30)
    assert call.cost_usd == Decimal("0.000111")


def test_an_unknown_model_has_no_cost_rather_than_a_wrong_one() -> None:
    assert cost_usd("some-future-model", 1000, 1000) is None


def test_a_successful_call_is_logged_with_input_output_and_usage(
    session: Session, business: Business
) -> None:
    llm = MockLlm()
    llm.queue({"pickup": "JFK"})

    result = complete_logged(
        session, business.id, "intake_parse", llm, "Extract.", "pick up at JFK", Pickup
    )

    [call] = logged(session, business)
    assert result.parsed.pickup == "JFK"
    assert call.purpose == "intake_parse"
    assert call.status == "ok"
    assert call.input == {"system": "Extract.", "user": "pick up at JFK"}
    assert call.output == '{"pickup": "JFK"}'
    assert (call.input_tokens, call.output_tokens) == (4, 2)  # the mock counts words
    assert call.latency_ms == 0
    assert call.cost_usd == Decimal(0)
    assert call.error is None


def test_a_failed_call_is_logged_with_the_raw_reply_and_re_raised(
    session: Session, business: Business
) -> None:
    llm = MockLlm()
    llm.queue("{not json")

    with pytest.raises(LlmError):
        complete_logged(session, business.id, "intake_parse", llm, "Extract.", "JFK", Pickup)

    [call] = logged(session, business)
    assert call.status == "invalid_output"
    assert call.output == "{not json"
    assert call.error


def test_a_timeout_is_logged_with_no_output(session: Session, business: Business) -> None:
    llm = MockLlm()
    llm.queue(LlmError("slow", status="timeout", model="claude-sonnet-5-5", latency_ms=20000))

    with pytest.raises(LlmError):
        complete_logged(session, business.id, "intake_parse", llm, "Extract.", "JFK", Pickup)

    [call] = logged(session, business)
    assert (call.status, call.output, call.latency_ms) == ("timeout", None, 20000)
    # Nothing came back, so the usage is unknown: no cost rather than a wrong $0.
    assert (call.input_tokens, call.output_tokens, call.cost_usd) == (None, None, None)


def test_a_failure_is_logged_as_a_warning_without_the_prompt(
    session: Session, business: Business, caplog: pytest.LogCaptureFixture
) -> None:
    llm = MockLlm()
    llm.queue(LlmError("HTTP 401 authentication_error", status="config_error", model="m"))

    with pytest.raises(LlmError):
        complete_logged(session, business.id, "intake_parse", llm, "Extract.", "Mr. Smith", Pickup)

    [record] = caplog.records
    assert record.levelname == "WARNING"
    assert "intake_parse" in record.getMessage()
    assert "config_error" in record.getMessage()
    assert "HTTP 401 authentication_error" in record.getMessage()
    assert "Mr. Smith" not in record.getMessage()
