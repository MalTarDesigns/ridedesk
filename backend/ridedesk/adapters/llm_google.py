"""Gemini through Google's official google-genai SDK, asking for JSON with a response schema."""

import time
from typing import Any

import httpx
import httpx2
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from ridedesk.adapters.llm import LlmError, LlmResult, LlmStatus, elapsed_ms, parse_reply

# Finish reasons where the model, or Google's filters, declined to answer.
REFUSED = frozenset(
    {
        types.FinishReason.SAFETY,
        types.FinishReason.RECITATION,
        types.FinishReason.BLOCKLIST,
        types.FinishReason.PROHIBITED_CONTENT,
        types.FinishReason.SPII,
        types.FinishReason.IMAGE_SAFETY,
        types.FinishReason.IMAGE_PROHIBITED_CONTENT,
        types.FinishReason.MODEL_ARMOR,
    }
)
# A normal end, or none reported: the reply is read and validated.
FINISHED = frozenset({types.FinishReason.STOP, types.FinishReason.FINISH_REASON_UNSPECIFIED})

# Gemini answers a bad API key with 400, not 401. These mark it as a config problem.
CONFIG_REASONS = frozenset({"API_KEY_INVALID", "API_KEY_EXPIRED"})
CONFIG_STATUSES = frozenset({"FAILED_PRECONDITION", "PERMISSION_DENIED", "UNAUTHENTICATED"})


GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/"


def gemini_http_options(timeout_seconds: float) -> types.HttpOptions:
    """The SDK's HTTP options: Google's address, the timeout in milliseconds, no retries.

    retry_options left as None makes the SDK try once, so each logged call is
    one request. A fixed base_url wins over GOOGLE_GEMINI_BASE_URL in the environment.
    """
    return types.HttpOptions(
        base_url=GEMINI_BASE_URL, timeout=round(timeout_seconds * 1000), retry_options=None
    )


class GeminiLlm:
    """Gemini through the generateContent API, with JSON output against the schema.

    The reply is still validated here, so a reply that does not fit is caught
    the same way for every provider.
    """

    def __init__(self, client: genai.Client, model: str, max_output_tokens: int = 8000) -> None:
        self.client = client
        self.model = model
        self.max_output_tokens = max_output_tokens

    def complete_json[T: BaseModel](self, system: str, user: str, schema: type[T]) -> LlmResult[T]:
        started = time.monotonic()
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=user,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    response_json_schema=schema.model_json_schema(),
                    max_output_tokens=self.max_output_tokens,
                ),
            )
        except errors.APIError as error:
            reason = f"HTTP {error.code} {error.status}"
            raise self._failed(reason, _status(error), started) from error
        except (httpx.TimeoutException, httpx2.TimeoutException) as error:
            raise self._failed(type(error).__name__, "timeout", started) from error
        except (httpx.RequestError, httpx2.RequestError) as error:
            raise self._failed(type(error).__name__, "error", started) from error
        except errors.UnknownApiResponseError as error:  # a reply body that is not JSON
            raise self._failed(type(error).__name__, "error", started) from error

        model = response.model_version or self.model
        usage = response.usage_metadata
        input_tokens = (usage.prompt_token_count or 0) if usage else None
        output_tokens = (
            # Thinking tokens are billed as output, so they count as output here.
            (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
            if usage
            else None
        )
        candidate = response.candidates[0] if response.candidates else None
        parts = candidate.content.parts if candidate and candidate.content else None
        raw = "".join(part.text for part in parts or [] if part.text and not part.thought)

        def failure(reason: str, status: LlmStatus) -> LlmError:
            return LlmError(
                reason,
                status=status,
                model=model,
                raw=raw,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=elapsed_ms(started),
            )

        feedback = response.prompt_feedback
        if candidate is None:
            if feedback and feedback.block_reason:
                raise failure(f"the prompt was blocked: {feedback.block_reason.value}", "refused")
            raise failure("the reply had no candidates", "error")
        finish = candidate.finish_reason or types.FinishReason.FINISH_REASON_UNSPECIFIED
        if finish in REFUSED:
            raise failure(f"the model declined the request: {finish.value}", "refused")
        if finish == types.FinishReason.MAX_TOKENS:
            raise failure("the reply was cut off at max_output_tokens", "truncated")
        if finish not in FINISHED:
            raise failure(f"the reply ended early: {finish.value}", "error")
        try:
            parsed = parse_reply(raw, schema)
        except ValueError as error:
            raise failure(str(error), "invalid_output") from error
        return LlmResult[T](
            parsed=parsed,
            raw=raw,
            model=model,
            input_tokens=input_tokens or 0,
            output_tokens=output_tokens or 0,
            latency_ms=elapsed_ms(started),
        )

    def _failed(self, reason: str, status: LlmStatus, started: float) -> LlmError:
        """A failed request as an LlmError. No reply came back, so the usage is unknown."""
        return LlmError(
            f"the model call failed: {reason}",
            status=status,
            model=self.model,
            latency_ms=elapsed_ms(started),
        )


def _status(error: errors.APIError) -> LlmStatus:
    """The LlmStatus for an HTTP error from the Gemini API."""
    if error.code == 429:  # rate limit or exhausted quota (RESOURCE_EXHAUSTED)
        return "rate_limited"
    if error.code in (401, 403, 404):  # bad key, no access, or an unknown model
        return "config_error"
    if error.code == 400:
        if error.status in CONFIG_STATUSES or _reasons(error) & CONFIG_REASONS:
            return "config_error"
        return "bad_request"
    if error.code in (408, 504):
        return "timeout"
    return "error"


def _reasons(error: errors.APIError) -> set[str]:
    """The `reason` of each ErrorInfo in the error body, such as API_KEY_INVALID."""
    body: Any = error.details
    if not isinstance(body, dict):
        return set()
    inner = body.get("error", body)
    details = inner.get("details") if isinstance(inner, dict) else None
    if not isinstance(details, list):
        return set()
    return {item["reason"] for item in details if isinstance(item, dict) and "reason" in item}
