# S-4 plan: Claude free-text parser with fallback and call logging

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** PR #4 open against `feat/s-3-booking-api`, waiting for review.
**Done:** Plan, tasks 1 to 7. Rebased onto the final S-3. All checks green locally.
**Next:** Merge after PR #2 and PR #3.
**Blockers:** None. Live calls wait on an Anthropic API key (see `project.md`, Needs from people); every test uses the mock.
**Notes:** The parse output is shaped by the configured `form_fields`, which are the source of truth for booking fields. Migration `0004_create_ai_calls` revises S-3's `0003`, so there is one Alembic head.

Decided now, built later:
- Price and payment method are not parsed. Neither is a form field, AI never sets a price, and the owner types his own price in the form (S-6.AC-2). The payment method is chosen in S-12.
- The server-side refusal fallback beta (a second model when the first declines) was considered and left out. A refusal is logged and the form opens empty, like any other failure, and the manual form already covers that case.
- The AI call log screen and evals: S-17.
- `ai_calls` holds customer PII (names, phone numbers, addresses in the prompts and replies). Retention: input and output are purged or redacted after a set number of days, built in a later story with the log viewer (S-17). Every endpoint that reads `ai_calls` must be scoped by `business_id`.
- AC-3 is proven offline only up to the prompt and the conversion: the tests show the model is given the right local date and weekday, and that its answer is read in the business timezone. Whether the model itself resolves "next Fri" correctly is measured by the S-17 evals.
- The parse endpoint is the owner's (a paid call): 403 until S-5 adds owner auth, which replaces `require_owner` with the owner session.

## Approach

**1. Anthropic adapter next to the mock.** `ridedesk/adapters/llm.py` gains `AnthropicLlm`, registered as `anthropic` in the LLM table, so the existing contract suite runs against it when a key is set and skips otherwise.

- The model comes from `RIDEDESK_LLM_MODEL`, default `claude-sonnet-5-5`. The key comes from `RIDEDESK_ANTHROPIC_API_KEY`, and a missing key raises `ProviderNotConfiguredError`.
- The request asks for JSON through structured outputs (`output_config.format` with the Pydantic schema), at low effort, with a timeout from `RIDEDESK_LLM_TIMEOUT_SECONDS` (default 20).
- The reply is parsed and validated in our code, so a bad reply is caught the same way for every provider.
- `LlmResult` gains `raw` (the reply text). `LlmError` carries a `status` (`invalid_output`, `truncated`, `timeout`, `refused`, `config_error`, `bad_request`, `rate_limited`, `error`), the raw reply and the token counts (null when nothing came back), because a failed call still costs money and has to be logged (deferred from S-2).
- The mock accepts a raw string (to script bad JSON) or an `LlmError` (to script a timeout), as well as a dict.

**2. Every call is logged.** A new `ai_calls` table (via `TenantMixin`): `purpose`, `model`, `status`, `input` (JSONB with the system and user prompts), `output` (raw reply), `error`, `input_tokens`, `output_tokens`, `latency_ms`, `cost_usd`, timestamps. `ridedesk/ai_calls.py` has `complete_logged()`, which wraps `LlmClient.complete_json`, writes one row per attempt whether it succeeds or fails, and re-raises failures. Cost comes from a per-model price table in USD per million tokens. A model missing from the table logs a null cost rather than a wrong one.

**3. Parse output built from the form.** `ridedesk/intake.py`:

- The model answers in a fixed, generic shape: a list of `{key, value, confidence}` plus an `unclear` list. The keys are the configured `form_fields` keys, so a new vertical needs no code.
- Code then normalizes each value by field type: numbers must be whole numbers, select values must be one of the options, datetimes become timezone-aware. Unknown keys are dropped. A value that does not fit its field is dropped and listed as unclear.
- The response (`IntakeParse`) holds `fields` (key to value and confidence), `missing` (required fields with no value), `unclear` (flagged by the model, below 0.6 confidence, or not valid for the field) and `fallback`.
- The system prompt is built from the vertical's `agent.instructions` and the form fields. It tells the model never to extract or suggest a price. The user's text is wrapped in tags and treated as data.

**4. Retry once, then fall back.** An `invalid_output` failure is retried once. Nothing else is retried: a cut-off reply (`truncated`) or a configuration error fails the same way twice, and the owner is waiting. The SDK runs with `max_retries=0`, so each `ai_calls` row is one HTTP request. When no attempt succeeds, the endpoint returns `fallback: true`, no fields, and every required field listed as missing, with status 200.

**5. Relative dates in the business timezone.** The user message carries the current local date, weekday and time in `businesses.timezone`. The model answers with a local datetime, which code reads in that timezone (or converts to it, if the model gave an offset). The clock is a FastAPI dependency, so tests pin it.

**6. Endpoint.** `POST /v1/businesses/{id}/intake/parse` with `{"text": ...}` (1 to 2000 characters). 404 for an unknown business. The `ai_calls` rows are committed whatever the outcome.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/adapters/llm.py` | `LlmError` details, `raw` on `LlmResult`, mock scripting, `AnthropicLlm` |
| `backend/ridedesk/adapters/registry.py`, `settings.py` | `anthropic` provider, model, key and timeout settings |
| `backend/ridedesk/models/ai_call.py`, `migrations/versions/0004_create_ai_calls.py` | `ai_calls` table |
| `backend/ridedesk/ai_calls.py` | `complete_logged()` and the price table |
| `backend/ridedesk/intake.py` | Prompt, LLM reply schema, normalization, retry and fallback |
| `backend/ridedesk/api/deps.py`, `api/v1/intake.py` | Business lookup and the parse endpoint |
| `backend/tests/test_llm_adapters.py`, `test_ai_calls.py`, `test_intake.py`, `test_intake_api.py` | Tests |
| `.env.example`, `README.md` | New variables, and a short "AI intake" section |

## Tasks

1. `LlmError` details, `raw`, mock scripting, with tests (test first). Verify: pytest.
2. `AnthropicLlm` and its settings and registry entry, with tests that use a fake SDK client for the request shape, usage, bad JSON, refusal and timeout mapping. Verify: pytest, mypy; the contract suite skips it without a key.
3. `ai_calls` model and migration, `complete_logged()` with cost. Verify: `test_models_match_migrations`, tests for a logged success and a logged failure.
4. Prompt, normalization and missing/unclear rules (test first). Verify: unit tests per field type and for low confidence.
5. Retry then fallback, and the business-timezone clock. Verify: tests for bad JSON then good, bad JSON twice, timeout, and "next Fri" across a UTC date boundary.
6. The endpoint. Verify: API tests for good output, fallback, 404, and one `ai_calls` row per attempt.
7. `.env.example` and README. Verify: ruff, ruff format, mypy strict and pytest all green.

## Verify

- Locally: ruff, ruff format, mypy strict and pytest all green against the `tmp/` Postgres cluster.
- No test needs an API key: `RIDEDESK_ANTHROPIC_API_KEY` unset during the run.
- On the PR: both CI jobs green.

## Review changes

Fixes from the review of PR #4:

1. The parse endpoint is a paid call, so it answers 403 until owner auth exists (S-5), through a `require_owner` dependency. Tested.
2. Request tags inside the customer's text are escaped, so the text cannot close its `<request>` fence. Tested with `</request>` and instructions in the text.
3. A call with no reply (a timeout, say) logs null tokens and null cost instead of $0. The SDK runs with `max_retries=0`, so each `ai_calls` row is one HTTP request (noted on the model).
4. Anthropic errors are handled most specific first, with distinct statuses (`config_error`, `bad_request`, `rate_limited`, `timeout`, `error`), the HTTP status and API error type in the logged error, and a `logger.warning` without the prompt.
5. A NaN or infinite confidence is invalid output (`allow_inf_nan=False`), so it is retried and then falls back instead of a 500. The `ai_calls` rows are committed even when the request fails after the call.
6. A reply cut off at `max_tokens` has its own status, `truncated`, and is not retried.
7. The LLM contract suite runs the real intake prompt and `Extraction` schema (skipped without a key).
8. Plan notes on `ai_calls` PII and retention, business scoping, how far AC-3 is proven offline, and the refusal fallback beta.
