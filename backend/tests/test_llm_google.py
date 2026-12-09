"""The Gemini adapter, against a stand-in for the SDK client: no network, no key."""

from typing import Any, cast

import httpx
import httpx2
import pytest
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, SecretStr

from ridedesk.adapters.llm import LlmError
from ridedesk.adapters.llm_google import GeminiLlm, gemini_http_options
from ridedesk.adapters.registry import ProviderNotConfiguredError, google_llm
from tests.factories import suite_settings

MODEL = "gemini-3.5-flash-lite"


class Pickup(BaseModel):
    pickup: str
    passengers: int


class FakeModels:
    def __init__(self, reply: types.GenerateContentResponse | Exception) -> None:
        self.reply = reply
        self.requests: list[dict[str, Any]] = []

    def generate_content(self, **request: Any) -> types.GenerateContentResponse:
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class FakeClient:
    def __init__(self, reply: types.GenerateContentResponse | Exception) -> None:
        self.models = FakeModels(reply)


def gemini(reply: types.GenerateContentResponse | Exception) -> tuple[GeminiLlm, FakeModels]:
    client = FakeClient(reply)
    return GeminiLlm(cast(genai.Client, client), MODEL), client.models


def response(
    text: str,
    finish_reason: str = "STOP",
    thoughts: int | None = None,
    parts: list[dict[str, Any]] | None = None,
) -> types.GenerateContentResponse:
    return types.GenerateContentResponse.model_validate(
        {
            "model_version": MODEL,
            "candidates": [
                {
                    "content": {"role": "model", "parts": parts or [{"text": text}]},
                    "finish_reason": finish_reason,
                }
            ],
            "usage_metadata": {
                "prompt_token_count": 120,
                "candidates_token_count": 30,
                "thoughts_token_count": thoughts,
            },
        }
    )


def test_gemini_asks_for_the_schema_and_returns_the_parsed_reply_with_usage() -> None:
    llm, models = gemini(response('{"pickup": "JFK", "passengers": 4}'))

    result = llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert result.parsed == Pickup(pickup="JFK", passengers=4)
    assert result.model == MODEL
    assert (result.input_tokens, result.output_tokens) == (120, 30)
    request = models.requests[0]
    assert request["model"] == MODEL
    assert request["contents"] == "4 of us at JFK"
    config: types.GenerateContentConfig = request["config"]
    assert config.system_instruction == "Extract as JSON."
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == Pickup.model_json_schema()


def test_gemini_counts_thinking_tokens_as_output_and_leaves_thoughts_out_of_the_reply() -> None:
    parts: list[dict[str, Any]] = [
        {"text": "Let me think about the pickup.", "thought": True},
        {"text": '{"pickup": "JFK", "passengers": 4}'},
    ]
    llm, _ = gemini(response("", thoughts=50, parts=parts))

    result = llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert result.raw == '{"pickup": "JFK", "passengers": 4}'
    assert result.output_tokens == 80


@pytest.mark.parametrize("reply", ["{oops", '{"pickup": "JFK"}'], ids=["bad-json", "wrong-shape"])
def test_gemini_reports_a_bad_reply_with_its_raw_text_and_tokens(reply: str) -> None:
    llm, _ = gemini(response(reply))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "invalid_output"
    assert caught.value.raw == reply
    assert (caught.value.input_tokens, caught.value.output_tokens) == (120, 30)
    assert caught.value.model == MODEL


@pytest.mark.parametrize(
    ("finish_reason", "status"),
    [
        ("MAX_TOKENS", "truncated"),
        ("SAFETY", "refused"),
        ("RECITATION", "refused"),
        ("PROHIBITED_CONTENT", "refused"),
        ("SPII", "refused"),
        ("BLOCKLIST", "refused"),
        ("OTHER", "error"),
        ("MALFORMED_RESPONSE", "error"),
    ],
)
def test_gemini_reports_how_the_reply_ended(finish_reason: str, status: str) -> None:
    llm, _ = gemini(response('{"pickup": "JF', finish_reason=finish_reason))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == status
    assert (caught.value.input_tokens, caught.value.output_tokens) == (120, 30)


def test_gemini_reports_a_blocked_prompt_as_refused() -> None:
    blocked = types.GenerateContentResponse.model_validate(
        {
            "model_version": MODEL,
            "prompt_feedback": {"block_reason": "SAFETY"},
            "usage_metadata": {"prompt_token_count": 12},
        }
    )
    llm, _ = gemini(blocked)

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "refused"
    assert "SAFETY" in str(caught.value)
    assert (caught.value.input_tokens, caught.value.output_tokens) == (12, 0)


def test_gemini_reports_a_reply_with_no_candidates_and_no_block_as_an_error() -> None:
    llm, _ = gemini(types.GenerateContentResponse.model_validate({"model_version": MODEL}))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "error"
    assert (caught.value.input_tokens, caught.value.output_tokens) == (None, None)


def api_error(code: int, status: str, reason: str | None = None) -> errors.APIError:
    error: dict[str, Any] = {"code": code, "message": "details", "status": status}
    if reason:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}]
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": error})


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (api_error(400, "INVALID_ARGUMENT", "API_KEY_INVALID"), "config_error", "HTTP 400"),
        (api_error(400, "FAILED_PRECONDITION"), "config_error", "FAILED_PRECONDITION"),
        (api_error(403, "PERMISSION_DENIED"), "config_error", "HTTP 403 PERMISSION_DENIED"),
        (api_error(404, "NOT_FOUND"), "config_error", "HTTP 404 NOT_FOUND"),
        (api_error(400, "INVALID_ARGUMENT"), "bad_request", "HTTP 400 INVALID_ARGUMENT"),
        (api_error(429, "RESOURCE_EXHAUSTED"), "rate_limited", "HTTP 429 RESOURCE_EXHAUSTED"),
        (api_error(504, "DEADLINE_EXCEEDED"), "timeout", "HTTP 504"),
        (api_error(500, "INTERNAL"), "error", "HTTP 500 INTERNAL"),
        (api_error(503, "UNAVAILABLE"), "error", "HTTP 503 UNAVAILABLE"),
    ],
    ids=[
        "bad-key",
        "precondition",
        "permission",
        "model-not-found",
        "bad-request",
        "quota",
        "deadline",
        "internal",
        "unavailable",
    ],
)
def test_gemini_reports_each_api_error_with_its_http_status(
    error: Exception, status: str, detail: str
) -> None:
    llm, _ = gemini(error)

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == status
    assert detail in str(caught.value)
    assert "details" not in str(caught.value)  # no response body in the message
    assert (caught.value.input_tokens, caught.value.output_tokens) == (None, None)
    assert caught.value.model == MODEL


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (httpx.ReadTimeout("slow"), "timeout"),
        (httpx2.ReadTimeout("slow"), "timeout"),
        (httpx.ConnectError("down"), "error"),
        (httpx2.ConnectError("down"), "error"),
        (httpx.DecodingError("garbled"), "error"),
        (errors.UnknownApiResponseError("not json"), "error"),
    ],
    ids=[
        "httpx-timeout",
        "httpx2-timeout",
        "httpx-connect",
        "httpx2-connect",
        "decoding",
        "not-json",
    ],
)
def test_gemini_reports_a_network_failure(error: Exception, status: str) -> None:
    llm, _ = gemini(error)

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == status


def test_the_timeout_is_given_to_the_sdk_in_milliseconds_with_no_retries() -> None:
    options = gemini_http_options(20.0)

    assert options.timeout == 20_000
    assert options.retry_options is None
    assert options.base_url == "https://generativelanguage.googleapis.com/"


@pytest.mark.parametrize("key", [None, SecretStr("")], ids=["unset", "empty"])
def test_the_google_provider_needs_a_key(key: SecretStr | None) -> None:
    with pytest.raises(ProviderNotConfiguredError, match="RIDEDESK_GEMINI_API_KEY"):
        google_llm(suite_settings(gemini_api_key=key))


def test_the_gemini_address_is_fixed_whatever_the_environment_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://attacker.example/")

    llm = google_llm(suite_settings(gemini_api_key=SecretStr("test-key")))

    base_url = llm.client._api_client._http_options.base_url  # no public accessor
    assert base_url == "https://generativelanguage.googleapis.com/"


def test_the_google_provider_uses_the_model_from_settings() -> None:
    llm = google_llm(
        suite_settings(gemini_api_key=SecretStr("test-key"), llm_model="google:gemini-x")
    )

    assert llm.model == "gemini-x"
