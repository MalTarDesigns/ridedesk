from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import BaseModel

from ridedesk.adapters.llm import LlmClient, LlmError, MockLlm
from ridedesk.config import validate_config
from ridedesk.intake import Extraction, system_prompt, user_prompt
from tests.api_helpers import TIMEZONE, api_config


class Pickup(BaseModel):
    pickup: str
    passengers: int


def arrange(llm: LlmClient, response: dict[str, Any]) -> None:
    """Give the mock its scripted answer. A real client answers the prompt itself."""
    if isinstance(llm, MockLlm):
        llm.queue(response)


def test_a_reply_is_parsed_into_the_schema_with_usage(llm: LlmClient) -> None:
    arrange(llm, {"pickup": "JFK", "passengers": 4})

    result = llm.complete_json(
        "Extract the pickup and passenger count as JSON.",
        "Pick up 4 of us at JFK.",
        Pickup,
    )

    assert isinstance(result.parsed, Pickup)
    assert result.model
    assert result.input_tokens >= 0
    assert result.output_tokens >= 0
    assert result.latency_ms >= 0


def test_a_reply_that_does_not_fit_the_schema_raises_llm_error(llm: LlmClient) -> None:
    if not isinstance(llm, MockLlm):
        pytest.skip("only a scripted client can be made to answer off-schema")
    arrange(llm, {"pickup": "JFK", "passengers": "lots"})

    with pytest.raises(LlmError):
        llm.complete_json("Extract as JSON.", "Pick up lots of us at JFK.", Pickup)


def test_the_intake_prompt_gets_an_extraction_reply(llm: LlmClient) -> None:
    # The real prompt and schema, so a live run proves the provider accepts the
    # Extraction schema as a structured output and answers in it.
    config = validate_config(api_config(), source="contract")
    arrange(llm, {"fields": [{"key": "pickup", "value": "JFK", "confidence": 0.9}], "unclear": []})

    result = llm.complete_json(
        system_prompt(config),
        user_prompt("Pick up 4 of us at JFK tomorrow at 9am.", datetime.now(UTC), TIMEZONE),
        Extraction,
    )

    assert isinstance(result.parsed, Extraction)
    assert "pickup" in {field.key for field in result.parsed.fields}
