"""Run a model call and save it to ai_calls, whether it works or not."""

import logging
import uuid
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from ridedesk.adapters.llm import LlmClient, LlmError, LlmResult
from ridedesk.models import AiCall

logger = logging.getLogger(__name__)

# USD per million tokens, (input, output), keyed by the bare model name the
# provider returns. Claude from Anthropic's price list on 12/03/2026; Gemini from
# Google's paid tier list (https://aistudio.google.com/docs/pricing) on 12/09/2026.
# On Google's free tier the real cost is zero: the log shows what the call would
# cost on a paid plan. A model missing here logs a null cost rather than a wrong one.
PRICES_PER_MTOK: dict[str, tuple[Decimal, Decimal]] = {
    "mock": (Decimal(0), Decimal(0)),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-sonnet-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    # The standing price. A 0.75 / 3.75 promotion runs until 12/31/2026.
    "gemini-3.8-flash": (Decimal("1.50"), Decimal("7.50")),
}


def cost_usd(model: str, input_tokens: int | None, output_tokens: int | None) -> Decimal | None:
    """The call's cost, or None when the model's price or the usage is unknown."""
    prices = PRICES_PER_MTOK.get(model)
    if prices is None or input_tokens is None or output_tokens is None:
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
        # No prompt or reply here: they can hold the customer's details.
        logger.warning(
            "LLM call failed: purpose=%s model=%s status=%s error=%s",
            purpose,
            error.model,
            error.status,
            error,
        )
        raise
    call.status = "ok"
    call.model, call.output = result.model, result.raw
    call.input_tokens, call.output_tokens = result.input_tokens, result.output_tokens
    call.latency_ms = result.latency_ms
    call.cost_usd = cost_usd(result.model, result.input_tokens, result.output_tokens)
    session.add(call)
    return result
