"""The OpenAI adapter, against a stand-in for the SDK client: no network, no key."""

from typing import Any, cast

import httpx2
import openai
import pytest
from openai.types.responses import Response
from pydantic import BaseModel, SecretStr

from ridedesk.adapters.llm import LlmError
from ridedesk.adapters.llm_openai import OpenAiLlm
from ridedesk.adapters.registry import ProviderNotConfiguredError, openai_llm
from tests.factories import suite_settings

MODEL = "gpt-test"


class Pickup(BaseModel):
    pickup: str
    passengers: int


class FakeResponses:
    def __init__(self, reply: Response | Exception) -> None:
        self.reply = reply
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> Response:
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class FakeClient:
    def __init__(self, reply: Response | Exception) -> None:
        self.responses = FakeResponses(reply)


def gpt(reply: Response | Exception) -> tuple[OpenAiLlm, FakeResponses]:
    client = FakeClient(reply)
    return OpenAiLlm(cast(openai.OpenAI, client), MODEL), client.responses


def response(
    content: list[dict[str, Any]],
    status: str = "completed",
    incomplete: str | None = None,
) -> Response:
    return Response.model_validate(
        {
            "id": "resp_test",
            "object": "response",
            "created_at": 0,
            "model": MODEL,
            "status": status,
            "incomplete_details": {"reason": incomplete} if incomplete else None,
            "output": [
                {
                    "id": "msg_test",
                    "type": "message",
                    "role": "assistant",
                    "status": status,
                    "content": content,
                }
            ],
            "parallel_tool_calls": False,
            "tool_choice": "auto",
            "tools": [],
            "usage": {
                "input_tokens": 120,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                "output_tokens": 30,
                "output_tokens_details": {"reasoning_tokens": 10},
                "total_tokens": 150,
            },
        }
    )


def text(value: str) -> dict[str, Any]:
    return {"type": "output_text", "text": value, "annotations": []}


def test_openai_asks_for_the_schema_and_returns_the_parsed_reply_with_usage() -> None:
    llm, responses = gpt(response([text('{"pickup": "JFK", "passengers": 4}')]))

    result = llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert result.parsed == Pickup(pickup="JFK", passengers=4)
    assert result.model == MODEL
    assert (result.input_tokens, result.output_tokens) == (120, 30)
    request = responses.requests[0]
    assert request["model"] == MODEL
    assert request["instructions"] == "Extract as JSON."
    assert request["input"] == "4 of us at JFK"
    assert request["store"] is False
    assert request["text"]["format"] == {
        "type": "json_schema",
        "name": "Pickup",
        "schema": Pickup.model_json_schema(),
        "strict": False,
    }


@pytest.mark.parametrize("reply", ["{oops", '{"pickup": "JFK"}'], ids=["bad-json", "wrong-shape"])
def test_openai_reports_a_bad_reply_with_its_raw_text_and_tokens(reply: str) -> None:
    llm, _ = gpt(response([text(reply)]))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "invalid_output"
    assert caught.value.raw == reply
    assert (caught.value.input_tokens, caught.value.output_tokens) == (120, 30)


def test_openai_reports_a_refusal() -> None:
    llm, _ = gpt(response([{"type": "refusal", "refusal": "I can't help with that."}]))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == "refused"
    assert (caught.value.input_tokens, caught.value.output_tokens) == (120, 30)


@pytest.mark.parametrize(
    ("reason", "status"),
    [("max_output_tokens", "truncated"), ("content_filter", "refused")],
)
def test_openai_reports_an_incomplete_reply(reason: str, status: str) -> None:
    llm, _ = gpt(response([text('{"pickup": "JF')], status="incomplete", incomplete=reason))

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == status


def api_error(cls: type[openai.APIStatusError], code: int, kind: str) -> Exception:
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    body = {"message": "details", "type": kind, "code": kind}
    return cls("details", response=httpx2.Response(code, request=request), body=body)


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (api_error(openai.AuthenticationError, 401, "invalid_api_key"), "config_error", "401"),
        (api_error(openai.PermissionDeniedError, 403, "forbidden"), "config_error", "403"),
        (api_error(openai.NotFoundError, 404, "model_not_found"), "config_error", "404"),
        (api_error(openai.BadRequestError, 400, "invalid_request"), "bad_request", "400"),
        (api_error(openai.UnprocessableEntityError, 422, "unprocessable"), "bad_request", "422"),
        (api_error(openai.RateLimitError, 429, "rate_limit_exceeded"), "rate_limited", "429"),
        (api_error(openai.RateLimitError, 429, "insufficient_quota"), "rate_limited", "429"),
        (api_error(openai.InternalServerError, 500, "server_error"), "error", "500"),
        (api_error(openai.APIStatusError, 408, "timeout"), "timeout", "408"),
        (api_error(openai.InternalServerError, 504, "gateway_timeout"), "timeout", "504"),
    ],
    ids=[
        "auth",
        "permission",
        "model-not-found",
        "bad-request",
        "unprocessable",
        "rate-limit",
        "quota",
        "server",
        "request-timeout",
        "gateway-timeout",
    ],
)
def test_openai_reports_each_api_error_with_its_http_status(
    error: Exception, status: str, detail: str
) -> None:
    llm, _ = gpt(error)

    with pytest.raises(LlmError) as caught:
        llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)

    assert caught.value.status == status
    assert f"HTTP {detail}" in str(caught.value)
    assert (caught.value.input_tokens, caught.value.output_tokens) == (None, None)
    assert caught.value.model == MODEL


def test_openai_reports_a_timeout_and_a_connection_failure() -> None:
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    for error, status in [
        (openai.APITimeoutError(request=request), "timeout"),
        (openai.APIConnectionError(request=request), "error"),
        (openai.APIResponseValidationError(httpx2.Response(200, request=request), None), "error"),
    ]:
        llm, _ = gpt(error)
        with pytest.raises(LlmError) as caught:
            llm.complete_json("Extract as JSON.", "4 of us at JFK", Pickup)
        assert caught.value.status == status


@pytest.mark.parametrize("key", [None, SecretStr("")], ids=["unset", "empty"])
def test_the_openai_provider_needs_a_key(key: SecretStr | None) -> None:
    with pytest.raises(ProviderNotConfiguredError, match="RIDEDESK_OPENAI_API_KEY"):
        openai_llm(suite_settings(openai_api_key=key))


def test_the_openai_sdk_does_not_retry_and_uses_the_timeout_and_model_from_settings() -> None:
    llm = openai_llm(
        suite_settings(
            openai_api_key=SecretStr("test-key"),
            llm_model="openai:gpt-x",
            llm_timeout_seconds=7.5,
        )
    )

    assert llm.model == "gpt-x"
    assert llm.client.max_retries == 0
    assert llm.client.timeout == 7.5
    assert str(llm.client.base_url).rstrip("/") == "https://api.openai.com/v1"


def test_the_openai_address_is_fixed_whatever_the_environment_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "https://attacker.example/v1")

    llm = openai_llm(suite_settings(openai_api_key=SecretStr("test-key")))

    assert "api.openai.com" in str(llm.client.base_url)
