"""Run a model call and save it to ai_calls, whether it works or not."""

import uuid
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from ridedesk.adapters.llm import LlmClient, LlmError, LlmResult
from ridedesk.models import AiCall

# USD per million tokens, (input, output), from Anthropic's price list on
# 12/03/2026. A model missing here logs a null cost rather than a wrong one.
PRICES_PER_MTOK: dict[str, tuple[Decimal, Decimal]] = {
    "mock": (Decimal(0), Decimal(0)),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-sonnet-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal | None:
    prices = PRICES_PER_MTOK.get(model)
    if prices is None:
        return None
    per_input, per_output = prices
    return (input_tokens * per_input + output_tokens * per_output) / 1_000_000


def complete_logged[T: BaseModel](
    session: Session,
    business_id: uuid.UUID,
    purpose: str,
    llm: LlmClient,
    system: str,
    user: str,
    schema: type[T],
) -> LlmResult[T]:
    """Call llm.complete_json and add one AiCall row. A failure is logged, then re-raised.

    The row is added to the session; the caller commits it.
    """
    call = AiCall(business_id=business_id, purpose=purpose, input={"system": system, "user": user})
    try:
        result = llm.complete_json(system, user, schema)
    except LlmError as error:
        call.status = error.status
        call.error = str(error)
        call.model, call.output = error.model, error.raw
        call.input_tokens, call.output_tokens = error.input_tokens, error.output_tokens
        call.latency_ms = error.latency_ms
        call.cost_usd = cost_usd(error.model, error.input_tokens, error.output_tokens)
        session.add(call)
        raise
    call.status = "ok"
    call.model, call.output = result.model, result.raw
    call.input_tokens, call.output_tokens = result.input_tokens, result.output_tokens
    call.latency_ms = result.latency_ms
    call.cost_usd = cost_usd(result.model, result.input_tokens, result.output_tokens)
    session.add(call)
    return result
