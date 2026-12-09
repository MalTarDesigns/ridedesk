# Design: model agnostic LLM layer, with Gemini free tier for the demo

Spec: `specs/ridedesk/model-agnostic-llm/spec.md` (AC-1 to AC-14). Issue: #29.

## Status
**State:** done
**Updated:** 2026-12-09
**Now:** Draft PR #30 open with proof, waiting for review.
**Done:** All tasks except 6. Four-lens review plus a re-review of the fixes (review.md). ruff, mypy and the full suite green with no keys: 1194 passed, 21 skipped.
**Next:** Live Gemini check with a free key (`RIDEDESK_GEMINI_API_KEY=... uv run pytest tests/contracts -k google`), then mark the PR ready. Setting the key on the live deploy is a separate Ops run.
**Blockers:** None.
**Notes:** No unifying library: official SDKs behind our own adapters (deviation from #29). `RIDEDESK_LLM_PROVIDER` stays the switch (`mock | anthropic | google | openai`). `RIDEDESK_LLM_MODEL` takes `<provider>:<model>`; the prefix must match the provider. A bare model is accepted for `anthropic` only (AC-4). Settings stores the bare name. The log records the bare name the provider returns, and prices are keyed by bare name. Gemini thinking tokens count as output. OpenAI uses the Responses API, non-strict schema, `store=False`. Demo model `google:gemini-3.5-flash-lite`.

## Approach

Keep `LlmClient`, `LlmResult`, `LlmError`, `LlmStatus`, `parse_reply` and `MockLlm` exactly as they are. Add two adapters, `GeminiLlm` and `OpenAiLlm`, built like `AnthropicLlm`. Each adapter makes one SDK call with SDK retries off, maps errors onto `LlmStatus`, and validates the reply with `parse_reply`. Each adapter gets one entry in the registry and one value in the settings `Literal`.

**Rejected: a unifying library.** Issue #29 suggested one. We deliberately do not use one:
- LiteLLM had malicious PyPI releases in 2026 (1.82.7 and 1.82.8 on 2026-03-24, 1.107.0 on 2026-10-21). It is a supply chain risk on a path that holds API keys.
- Pydantic AI hides an output retry, so one call can be two requests. That breaks AC-11 and the one row per request rule. It also pins `google-genai<3`, and it is an agent framework, which is more than we need.
- any-llm has coarse errors (no refusal or truncation types). It also has no Gemini structured output on the Responses path, so AC-8 cannot be met.

Two small adapters cost about 150 lines each. They keep every guarantee we have today. A fourth provider is one adapter, one registry entry and one `Literal` value.

**Rejected: a single `live` provider that reads the prefix.** The contract tests parametrize over registry keys. With one `live` key, they could test only one provider per run (AC-12).

## Config shape (AC-1, AC-3, AC-4, AC-5, AC-6)

| `RIDEDESK_LLM_PROVIDER` | `RIDEDESK_LLM_MODEL` | Result |
|---|---|---|
| `mock` (default) | anything with a known prefix, or bare | `MockLlm`, model ignored, no key |
| `anthropic` | `claude-sonnet-5-5` (bare, today's deploy) | Claude, unchanged (AC-4) |
| `anthropic` | `anthropic:claude-sonnet-5-5` | Claude |
| `google` | `google:gemini-3.5-flash-lite` | Gemini |
| `openai` | `openai:<model>` | OpenAI |
| `google` or `openai` | bare, or another provider's prefix | refuse to start: "RIDEDESK_LLM_PROVIDER=google needs RIDEDESK_LLM_MODEL=google:<model>" |
| any | `acme:x` | refuse to start, listing `anthropic, google, openai` (AC-6) |

Rules, all in one `model_validator(mode="after")` in `backend/ridedesk/settings.py`:
- Split `llm_model` on the first `:`. If there is no `:`, the model is bare.
- An unknown prefix fails (AC-6). The supported list is `get_args(LlmProvider)` minus `mock`.
- When the provider is not `mock`, a prefix must equal the provider. A bare model is accepted only for `anthropic`.
- Store the bare part back in `llm_model`. The registry and `evals.py` then need no change.

Why the provider stays the switch: `suite_settings` pins `llm_provider="mock"` but reads `llm_model` from the shell. If the prefix alone switched providers, a developer's `RIDEDESK_LLM_MODEL=google:...` would send test traffic to Google (breaks AC-3). The bare-is-anthropic-only rule also catches the `.env.example` default (`claude-sonnet-5-5`) left in place by mistake with `provider=google`.

Model names with a colon (OpenAI fine-tunes, `ft:...`) need the prefixed form, `openai:ft:...`. The split is on the first colon only.

Keys (AC-2, AC-5): `anthropic_api_key`, `gemini_api_key`, `openai_api_key`, all `SecretStr | None`. Each factory in `registry.py` raises `ProviderNotConfiguredError("set RIDEDESK_<X>_API_KEY")` when its key is unset or empty, like `anthropic_llm`.

## Model name and cost (AC-9, AC-10)

- `LlmResult.model` and `LlmError.model` hold the **bare name the provider returns**: Anthropic `message.model` (as today), Gemini `response.model_version or self.model`, OpenAI `response.model`. On a transport or HTTP error, use the configured bare name.
- `cost_usd` looks up that bare name in `PRICES_PER_MTOK`. There is no prefix, so existing rows and keys stay valid, `String(100)` fits, and the frontend and `api/v1/ai_calls.py` need no change.
- New prices in `backend/ridedesk/ai_calls.py` (paid list prices per 1M tokens, source https://aistudio.google.com/docs/pricing, checked 2026-12-09):

| Model | Input | Output | Why listed |
|---|---|---|---|
| `gemini-3.5-flash-lite` | 0.30 | 2.50 | demo model, Google's recommended pick for new projects |
| `gemini-3.8-flash` | 1.50 | 7.50 | the step-up model for evals. This is the standing price. The 0.75/3.75 promo ends 2026-12-31, and a hardcoded promo price would quietly be wrong from January. |

- Other Gemini models and all OpenAI models are left out, so they log a null cost (AC-10). We do not invent OpenAI prices.
- Gemini `output_tokens = candidates_token_count + (thoughts_token_count or 0)`, because thinking tokens are billed as output. `input_tokens = prompt_token_count`. A missing count becomes 0 on success, or None on failure when `usage_metadata` is absent.

## Components

**`backend/ridedesk/adapters/llm.py`.** Unchanged, except `_since` is renamed to `elapsed_ms` so the new modules can import it.

**`backend/ridedesk/adapters/llm_google.py`: `GeminiLlm(client: genai.Client, model: str, max_output_tokens: int = 8000)`.**
- Call: `client.models.generate_content(model, contents=user, config=GenerateContentConfig(system_instruction=system, response_mime_type="application/json", response_json_schema=schema.model_json_schema(), max_output_tokens=...))`. Gemini silently strips keywords like `minLength`. That is fine, because `parse_reply` validates.
- Raw text: join the `text` of `candidates[0].content.parts`, skipping parts with `thought=True`. Do not use `response.text`, which warns on mixed parts.
- Factory `google_llm(settings)`: `genai.Client(api_key=..., vertexai=False, http_options=HttpOptions(timeout=round(settings.llm_timeout_seconds * 1000)))`. The timeout is in milliseconds. `retry_options` stays None, which means no retries. Build the `HttpOptions` in a small helper, `gemini_http_options(settings)`, so a test can check the units and the absent retries without reading SDK internals.

**`backend/ridedesk/adapters/llm_openai.py`: `OpenAiLlm(client: openai.OpenAI, model: str, max_output_tokens: int = 8000)`.**
- We use the Responses API, not Chat Completions. OpenAI recommends it for new work, and newer models ship there first. The mapping is the same size either way.
- Call: `client.responses.create(model, instructions=system, input=user, max_output_tokens=..., store=False, text={"format": {"type": "json_schema", "name": schema.__name__, "schema": schema.model_json_schema(), "strict": False}})`.
- Non-strict, because strict mode needs every property required and `additionalProperties: false`. Our schemas have optional and defaulted fields, so a strict rewrite would change their meaning. `parse_reply` validates either way.
- `store=False`: OpenAI does not keep the conversation.
- Raw text is `response.output_text`. Usage is `response.usage.input_tokens` and `output_tokens` (reasoning is already included).
- Factory `openai_llm(settings)`: `openai.OpenAI(api_key=..., timeout=settings.llm_timeout_seconds, max_retries=0)`.

**`backend/ridedesk/adapters/registry.py`.** `LLM` gets `"google": google_llm` and `"openai": openai_llm`.

**`backend/ridedesk/settings.py`.** `LlmProvider = Literal["mock", "anthropic", "google", "openai"]`, the two new keys, and the validator above. The `test_adapter_registry` guard stays true.

### Status mapping (AC-8)

| Status | Gemini | OpenAI |
|---|---|---|
| `config_error` | `ClientError` 401, 403, 404. Also 400 whose `details` carry reason `API_KEY_INVALID`, or status `FAILED_PRECONDITION` (Gemini reports a bad key as 400) | `AuthenticationError`, `PermissionDeniedError`, `NotFoundError` |
| `bad_request` | any other `ClientError` 400 | `BadRequestError`, `UnprocessableEntityError` |
| `rate_limited` | any 429, plain or `RESOURCE_EXHAUSTED` quota | `RateLimitError`, including `insufficient_quota` |
| `timeout` | `httpx.TimeoutException` (raw, not `APIError`) | `APITimeoutError`, caught before `APIConnectionError` |
| `refused` | `prompt_feedback.block_reason` set (no candidates), or `finish_reason` in SAFETY, RECITATION, BLOCKLIST, PROHIBITED_CONTENT, SPII, IMAGE_SAFETY | a `refusal` content item, or `incomplete_details.reason == "content_filter"` |
| `truncated` | `finish_reason == MAX_TOKENS` | `incomplete_details.reason == "max_output_tokens"` |
| `invalid_output` | `parse_reply` fails, with raw text and tokens | same |
| `error` | `ServerError` 5xx, any other `APIError` code, other `httpx.TransportError`, `finish_reason` OTHER or another unknown value | `InternalServerError`, any other `APIStatusError`, `APIConnectionError` |

Error messages are `f"the model call failed: HTTP {code} {status}"`, the same as Anthropic's. They never include response bodies or prompts.

## Data flow

Env, then `Settings` (prefix validated, bare model stored), then `build_adapters` (key checked, SDK client built with no retries and the timeout), then `complete_logged`, then `adapter.complete_json`. That is one HTTP request. The SDK error or reply becomes `LlmResult` or `LlmError`. `complete_logged` writes one `ai_calls` row with the bare model, tokens, latency and `cost_usd`. Callers are untouched, so retry on `invalid_output` only (AC-8) holds.

## Contract tests (AC-12)

`suite_settings` already reads unpinned fields from the environment, so `RIDEDESK_<X>_API_KEY` in the shell reaches the factories today. Only the model needs care. In `backend/tests/contracts/conftest.py`, the `llm` fixture passes `llm_model=CONTRACT_MODELS[name]`:

| Provider | Contract model |
|---|---|
| `anthropic` | `claude-sonnet-5-5` |
| `google` | `gemini-3.5-flash-lite` |
| `openai` | confirm a current model id in OpenAI's docs when implementing |

A provider with no key raises `ProviderNotConfiguredError` and is skipped. With no keys set, the suite passes on the mock alone (AC-3). A live Gemini run is free.

## Evals workflow (AC-13)

In `.github/workflows/evals.yml`:
- Stays `workflow_dispatch` only. The `model` input defaults to `anthropic:claude-sonnet-5-5`.
- A first step reads the input through `env: MODEL: ${{ inputs.model }}`, never interpolated into `run`, which prevents script injection. It writes `provider=${MODEL%%:*}` to `$GITHUB_OUTPUT`.
- The eval step sets `RIDEDESK_LLM_PROVIDER` from that output and `RIDEDESK_LLM_MODEL: ${{ inputs.model }}`.
- Only the matching key is set, for example `RIDEDESK_GEMINI_API_KEY: ${{ startsWith(inputs.model, 'google:') && secrets.GEMINI_API_KEY || '' }}`. The same pattern covers `ANTHROPIC_API_KEY` and `OPENAI_API_KEY`.
- A bad or bare input fails in `Settings` with the message from the validator.
- Update the comment: the workflow calls a real model, which costs money unless the key is free tier.

## Dependencies

- `cd backend && uv add "google-genai>=3.8" "openai>=3.66"`. This updates `pyproject.toml` and `uv.lock`, and the lock carries hashes.
- `uv sync --frozen` in CI and the Dockerfile then picks them up.
- Both are first-party vendor SDKs and both ship type hints, which mypy strict needs.

## Files

| Path | Change |
|---|---|
| `backend/pyproject.toml`, `backend/uv.lock` | add `google-genai`, `openai` |
| `backend/ridedesk/settings.py` | `LlmProvider` Literal, two keys, prefix validator |
| `backend/ridedesk/adapters/llm.py` | rename `_since` to `elapsed_ms` |
| `backend/ridedesk/adapters/llm_google.py` | new, `GeminiLlm` |
| `backend/ridedesk/adapters/llm_openai.py` | new, `OpenAiLlm` |
| `backend/ridedesk/adapters/registry.py` | `google_llm`, `openai_llm`, two `LLM` entries |
| `backend/ridedesk/ai_calls.py` | two Gemini prices |
| `backend/tests/test_settings.py` | the config shape table as tests |
| `backend/tests/test_llm_google.py`, `backend/tests/test_llm_openai.py` | new, fake clients like `FakeMessages`/`FakeClient` |
| `backend/tests/contracts/conftest.py` | per-provider `llm_model` |
| `backend/tests/test_ai_calls*` (existing) | Gemini cost with thinking tokens |
| `.github/workflows/evals.yml` | provider from prefix, matching secret |
| `.env.example` (repo root; the spec's `backend/.env.example` does not exist) | three keys, `RIDEDESK_LLM_MODEL=anthropic:claude-sonnet-5-5`, Gemini demo example |
| `docs/design-decisions.md` | new decision: own adapters over official SDKs, the #29 deviation and reasons |
| `README.md`, `docs/testing-guide.md`, `docs/demo-script.md`, `docs/deploy.md` | provider choice, free tier demo setup, free tier data warning |

## Build sequence

1. **Deps.** Run `uv add`. Check that `uv run python -c "import google.genai, openai"` and `uv run mypy` pass.
2. **Settings.** Add the Literal (temporarily without the new values, see 3), the keys and the validator, with tests for every row of the config table. Rename `elapsed_ms`. Run the full suite green.
3. **Gemini.** Add `GeminiLlm`, `google_llm`, `"google"` in the registry and in the Literal, in one step so the registry guard stays green. Add the tests below.
4. **OpenAI.** The same, for `OpenAiLlm`.
5. **Cost and contracts.** Add the prices and the cost test. Add per-provider models in the contract conftest. With no keys, the suite passes and skips anthropic, google and openai.
6. **Live check (developer, own free Gemini key).** Run `RIDEDESK_GEMINI_API_KEY=... uv run pytest tests/contracts -k google`. Confirm that `model_version` equals `gemini-3.5-flash-lite`, so the price matches. Confirm that a deliberately bad key logs `config_error`.
7. **Evals workflow.** Edit it, run `actionlint` if available, and do not trigger it.
8. **Docs** (AC-14).
9. **Gate.** `ruff check`, `ruff format --check`, `mypy`, `pytest` with no keys set.

## Tests per adapter (fake client, no network)

- Every row of the status mapping table, one parametrized test per provider.
- A good reply parses into `LlmResult`, with model, tokens and latency.
- An off-schema reply gives `invalid_output`, with raw text and token counts (AC-7).
- Gemini: thinking tokens are added to output. Thought parts are left out of the raw text. A block reason with no candidates gives `refused`, with token counts if present.
- Gemini: `gemini_http_options` gives 20000 ms for 20 s, and `retry_options is None`.
- OpenAI: `max_retries == 0`, and the timeout equals the setting. The request is sent with `store=False` and `strict: False`.
- Each factory: an unset or empty key raises `ProviderNotConfiguredError` naming the variable. The model comes from settings.
- Settings: unknown prefix, mismatched prefix, bare model with google or openai, legacy bare anthropic, prefix stripped, mock ignores the model.

## Cross-cutting

- **Security.** Keys are `SecretStr`, read only in the factories, and passed explicitly. `vertexai=False`, and a fixed base URL for both Gemini and OpenAI, so stray `GOOGLE_GEMINI_BASE_URL` or `OPENAI_BASE_URL` variables cannot send keys and prompts elsewhere (added after security review). No prompt or reply text goes to app logs. `ai_calls` already stores prompts in the database, as today. The free tier data warning lives in the docs only: we cannot detect a free key (spec, out of scope), so a startup warning would fire on paid keys too. YAGNI.
- **Performance.** The same single call with the same 20 s bound. Gemini thinking stays at the model default. Evals will show whether `thinking_level` needs lowering.
- **Error handling.** A retired or renamed model returns 404, which maps to `config_error`, never a crash (spec failure mode).

## Open questions

- The OpenAI contract model id: confirm a current one from OpenAI's docs during implementation. It stays unpriced.
- Whether Gemini's `model_version` matches the price key exactly. Step 6 confirms it. If it does not, log the configured name for Gemini instead.
- Whether `google-genai` 3.8 surfaces transport errors as `httpx` or `httpx2` exceptions (the Anthropic tests use `httpx2`). Confirm in step 3 and catch the right base class.
