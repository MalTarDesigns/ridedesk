"""OpenAI models through the official openai SDK's Responses API, asking for JSON with a schema."""

import time

import openai
from pydantic import BaseModel

from ridedesk.adapters.llm import LlmError, LlmResult, LlmStatus, elapsed_ms, parse_reply

OPENAI_BASE_URL = "https://api.openai.com/v1"


class OpenAiLlm:
    """An OpenAI model through the Responses API, with JSON output against the schema.

    The schema is sent non-strict: strict mode needs every field required, and
    our schemas have optional fields. The reply is validated here either way.
    """

    def __init__(self, client: openai.OpenAI, model: str, max_output_tokens: int = 8000) -> None:
        self.client = client
        self.model = model
        self.max_output_tokens = max_output_tokens

    def complete_json[T: BaseModel](self, system: str, user: str, schema: type[T]) -> LlmResult[T]:
        started = time.monotonic()
        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=system,
                input=user,
                max_output_tokens=self.max_output_tokens,
                # OpenAI keeps no copy of the conversation.
                store=False,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": schema.__name__,
                        "schema": schema.model_json_schema(),
                        "strict": False,
                    }
                },
            )
        # Most specific first: each subclass must come before its base class.
        except (
            openai.AuthenticationError,
            openai.PermissionDeniedError,
            openai.NotFoundError,  # an unknown model name
        ) as error:
            raise self._failed(error, "config_error", started) from error
        except (openai.BadRequestError, openai.UnprocessableEntityError) as error:
            raise self._failed(error, "bad_request", started) from error
        except openai.RateLimitError as error:  # includes insufficient_quota
            raise self._failed(error, "rate_limited", started) from error
        except openai.APIStatusError as error:
            # A gateway or request timeout on OpenAI's side, as Gemini's are mapped.
            status: LlmStatus = "timeout" if error.status_code in (408, 504) else "error"
            raise self._failed(error, status, started) from error
        except openai.APITimeoutError as error:
            raise self._failed(error, "timeout", started) from error
        except openai.APIError as error:  # a dropped connection, or a reply the SDK cannot read
            raise self._failed(error, "error", started) from error

        raw = response.output_text
        usage = response.usage
        input_tokens = usage.input_tokens if usage else None
        output_tokens = usage.output_tokens if usage else None

        def failure(reason: str, status: LlmStatus) -> LlmError:
            return LlmError(
                reason,
                status=status,
                model=response.model,
                raw=raw,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=elapsed_ms(started),
            )

        refusal = _refusal(response)
        incomplete = response.incomplete_details.reason if response.incomplete_details else None
        if refusal is not None or incomplete == "content_filter":
            raise failure("the model declined the request", "refused")
        if incomplete == "max_output_tokens":
            raise failure("the reply was cut off at max_output_tokens", "truncated")
        if response.status not in (None, "completed"):
            raise failure(f"the reply ended early: {response.status}", "error")
        try:
            parsed = parse_reply(raw, schema)
        except ValueError as error:
            raise failure(str(error), "invalid_output") from error
        return LlmResult[T](
            parsed=parsed,
            raw=raw,
            model=response.model,
            input_tokens=input_tokens or 0,
            output_tokens=output_tokens or 0,
            latency_ms=elapsed_ms(started),
        )

    def _failed(self, error: openai.APIError, status: LlmStatus, started: float) -> LlmError:
        """An API error as an LlmError, with the HTTP status and OpenAI's error code."""
        if isinstance(error, openai.APIStatusError):
            detail = error.code or type(error).__name__
            reason = f"HTTP {error.status_code} {detail}"
        else:
            reason = type(error).__name__
        return LlmError(
            f"the model call failed: {reason}",
            status=status,
            model=self.model,
            latency_ms=elapsed_ms(started),
        )


def _refusal(response: openai.types.responses.Response) -> str | None:
    """The model's refusal text, when it refused instead of answering."""
    for item in response.output:
        if item.type != "message":
            continue
        for content in item.content:
            if content.type == "refusal":
                return content.refusal
    return None
