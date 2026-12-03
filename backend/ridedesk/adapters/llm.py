import json
import time
from collections import deque
from typing import Any, Literal, Protocol

import anthropic
from pydantic import BaseModel, ValidationError

LlmStatus = Literal["invalid_output", "timeout", "refused", "error"]


class LlmError(RuntimeError):
    """The model call failed or returned something that does not fit the schema.

    A failed call can still have cost tokens, so the error carries whatever the
    provider returned, for the call log.
    """

    def __init__(
        self,
        message: str,
        *,
        status: LlmStatus = "error",
        model: str = "",
        raw: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: int = 0,
    ) -> None:
        super().__init__(message)
        self.status: LlmStatus = status
        self.model = model
        self.raw = raw
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.latency_ms = latency_ms


class LlmResult[T: BaseModel](BaseModel):
    parsed: T
    raw: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


class LlmClient(Protocol):
    def complete_json[T: BaseModel](self, system: str, user: str, schema: type[T]) -> LlmResult[T]:
        """Ask for JSON matching schema. Raises LlmError when it does not fit."""
        ...


def parse_reply[T: BaseModel](raw: str, schema: type[T]) -> T:
    """Read a reply as JSON and validate it. Raises ValueError when it does not fit."""
    try:
        return schema.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as error:
        raise ValueError(f"reply does not match {schema.__name__}") from error


class MockLlm:
    """Replays responses queued by a test, in order, and validates them like a real call.

    Queue a dict for a well-formed reply, a string for a raw reply (bad JSON,
    say), or an LlmError to make the call fail that way (a timeout, say).
    """

    def __init__(self) -> None:
        self.responses: deque[dict[str, Any] | str | LlmError] = deque()
        self.calls: list[tuple[str, str]] = []

    def queue(self, response: dict[str, Any] | str | LlmError) -> None:
        self.responses.append(response)

    def complete_json[T: BaseModel](self, system: str, user: str, schema: type[T]) -> LlmResult[T]:
        self.calls.append((system, user))
        if not self.responses:
            raise LlmError("no mock response queued", model="mock")
        response = self.responses.popleft()
        if isinstance(response, LlmError):
            raise response
        raw = response if isinstance(response, str) else json.dumps(response)
        input_tokens, output_tokens = len(user.split()), len(raw.split())
        try:
            parsed = parse_reply(raw, schema)
        except ValueError as error:
            raise LlmError(
                str(error),
                status="invalid_output",
                model="mock",
                raw=raw,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ) from error
        return LlmResult[T](
            parsed=parsed,
            raw=raw,
            model="mock",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=0,
        )


class AnthropicLlm:
    """Claude through the Anthropic Messages API, asking for JSON with structured outputs.

    The reply is still validated here, so a reply that does not fit is caught
    the same way for every provider.
    """

    def __init__(self, client: anthropic.Anthropic, model: str, max_tokens: int = 8000) -> None:
        self.client = client
        self.model = model
        self.max_tokens = max_tokens

    def complete_json[T: BaseModel](self, system: str, user: str, schema: type[T]) -> LlmResult[T]:
        started = time.monotonic()
        try:
            message = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                # Extraction is routine work: low effort keeps the owner's wait short.
                output_config={
                    "effort": "low",
                    "format": {
                        "type": "json_schema",
                        "schema": anthropic.transform_schema(schema.model_json_schema()),
                    },
                },
            )
        except anthropic.APIError as error:
            timed_out = isinstance(error, anthropic.APITimeoutError)
            raise LlmError(
                f"the model call failed: {type(error).__name__}",
                status="timeout" if timed_out else "error",
                model=self.model,
                latency_ms=_since(started),
            ) from error

        raw = "".join(block.text for block in message.content if block.type == "text")

        def failure(reason: str, status: LlmStatus) -> LlmError:
            return LlmError(
                reason,
                status=status,
                model=message.model,
                raw=raw,
                input_tokens=message.usage.input_tokens,
                output_tokens=message.usage.output_tokens,
                latency_ms=_since(started),
            )

        if message.stop_reason == "refusal":
            raise failure("the model declined the request", "refused")
        if message.stop_reason == "max_tokens":
            raise failure("the reply was cut off at max_tokens", "invalid_output")
        try:
            parsed = parse_reply(raw, schema)
        except ValueError as error:
            raise failure(str(error), "invalid_output") from error
        return LlmResult[T](
            parsed=parsed,
            raw=raw,
            model=message.model,
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            latency_ms=_since(started),
        )


def _since(started: float) -> int:
    return round((time.monotonic() - started) * 1000)
