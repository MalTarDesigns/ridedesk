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
    assert call.cost_usd == Decimal(0)
