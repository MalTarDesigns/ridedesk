"""The LLM adapters' failure details, which the call log and the retry depend on.

The Anthropic adapter runs against a stand-in for the SDK client, so no test
makes a network call or needs a key.
"""

from typing import Any, cast

import anthropic
import httpx2
import pytest
from anthropic.types import Message
from pydantic import BaseModel, SecretStr

from ridedesk.adapters.llm import AnthropicLlm, LlmError, MockLlm
from ridedesk.adapters.registry import ProviderNotConfiguredError, anthropic_llm
from ridedesk.settings import Settings
from tests.factories import suite_settings


class Pickup(BaseModel):
    pickup: str
    passengers: int


class FakeMessages:
    def __init__(self, reply: Message | Exception) -> None:
        self.reply = reply
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> Message:
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class FakeClient:
    def __init__(self, reply: Message | Exception) -> None:
        self.messages = FakeMessages(reply)


def message(text: str, stop_reason: str = "end_turn") -> Message:
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-5",
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": 30},
        }
    )


def claude(reply: Message | Exception) -> tuple[AnthropicLlm, FakeMessages]:
    client = FakeClient(reply)
    return AnthropicLlm(cast(anthropic.Anthropic, client), "claude-sonnet-5-5"), client.messages


def test_anthropic_asks_for_the_schema_and_returns_the_parsed_reply_with_usage() -> None:
    llm, messages = claude(message('{"pickup": "JFK", "passengers": 4}'))

    result = llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert result.parsed == Pickup(pickup="JFK", passengers=4)
    assert result.raw == '{"pickup": "JFK", "passengers": 4}'
    assert result.model == "claude-sonnet-5-5"
    assert (result.input_tokens, result.output_tokens) == (120, 30)
    request = messages.requests[0]
    assert request["model"] == "claude-sonnet-5-5"
    assert request["system"] == "Extract as JSON."
    assert request["messages"] == [{"role": "user", "content": "4 of us at JFK"}]
    output_format = request["output_config"]["format"]
    assert output_format["type"] == "json_schema"
    assert set(output_format["schema"]["properties"]) == {"pickup", "passengers"}


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        (message("not json at all"), "invalid_output"),
        (message('{"pickup": "JFK", "passengers": "lots"}'), "invalid_output"),
        (message('{"pickup": "JF', stop_reason="max_tokens"), "truncated"),
        (message("", stop_reason="refusal"), "refused"),
    ],
    ids=["bad-json", "off-schema", "cut-off", "refusal"],
)
def test_anthropic_reports_a_bad_reply_with_its_raw_text_and_tokens(
    reply: Message, status: str
) -> None:
    llm, _ = claude(reply)

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == status
    assert caught.value.raw == reply.content[0].text  # type: ignore[union-attr]
    assert (caught.value.input_tokens, caught.value.output_tokens) == (120, 30)


def test_anthropic_reports_a_timeout() -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    llm, _ = claude(anthropic.APITimeoutError(request=request))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "timeout"
    assert caught.value.raw is None
    # Nothing came back, so the usage is unknown, not zero.
    assert (caught.value.input_tokens, caught.value.output_tokens) == (None, None)


def api_error(cls: type[anthropic.APIStatusError], code: int, kind: str) -> Exception:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    body = {"type": "error", "error": {"type": kind, "message": "details"}}
    return cls("details", response=httpx2.Response(code, request=request), body=body)


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (
            api_error(anthropic.AuthenticationError, 401, "authentication_error"),
            "config_error",
            "HTTP 401 authentication_error",
        ),
        (
            api_error(anthropic.PermissionDeniedError, 403, "permission_error"),
            "config_error",
            "HTTP 403 permission_error",
        ),
        (
            api_error(anthropic.NotFoundError, 404, "not_found_error"),
            "config_error",
            "HTTP 404 not_found_error",
        ),
        (
            api_error(anthropic.BadRequestError, 400, "invalid_request_error"),
            "bad_request",
            "HTTP 400 invalid_request_error",
        ),
        (
            api_error(anthropic.RateLimitError, 429, "rate_limit_error"),
            "rate_limited",
            "HTTP 429 rate_limit_error",
        ),
        (
            api_error(anthropic.InternalServerError, 529, "overloaded_error"),
            "error",
            "HTTP 529 overloaded_error",
        ),
    ],
    ids=["auth", "permission", "model-not-found", "bad-request", "rate-limit", "overloaded"],
)
def test_anthropic_reports_each_api_error_with_its_http_status_and_type(
    error: Exception, status: str, detail: str
) -> None:
    llm, _ = claude(error)

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == status
    assert detail in str(caught.value)
    assert (caught.value.input_tokens, caught.value.output_tokens) == (None, None)


def test_anthropic_reports_a_connection_failure_as_an_error() -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    llm, _ = claude(anthropic.APIConnectionError(request=request))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "error"


@pytest.mark.parametrize("key", [None, SecretStr("")], ids=["unset", "empty"])
def test_the_anthropic_provider_needs_a_key(key: SecretStr | None) -> None:
    with pytest.raises(ProviderNotConfiguredError):
        anthropic_llm(suite_settings(anthropic_api_key=key))


def test_the_anthropic_provider_uses_the_model_from_settings() -> None:
    llm = anthropic_llm(
        suite_settings(anthropic_api_key=SecretStr("test-key"), llm_model="claude-x")
    )

    assert llm.model == "claude-x"


def test_the_sdk_does_not_retry_so_each_logged_call_is_one_request() -> None:
    llm = anthropic_llm(suite_settings(anthropic_api_key=SecretStr("test-key")))

    assert llm.client.max_retries == 0


def test_the_model_defaults_to_sonnet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RIDEDESK_LLM_MODEL", raising=False)

    assert Settings(_env_file=None).llm_model == "claude-sonnet-5-5"


def test_the_mock_scripts_bad_json_with_the_raw_reply() -> None:
    llm = MockLlm()
    llm.queue("{oops")

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "invalid_output"
    assert caught.value.raw == "{oops"


def test_the_mock_scripts_a_failure() -> None:
    llm = MockLlm()
    llm.queue(LlmError("slow", status="timeout"))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "timeout"
