# Review: model agnostic LLM layer

Four reviewers (correctness, security, regressions, requirement gaps) read the uncommitted diff on `feat/model-agnostic-llm` against `origin/main` (HEAD `c674dae`). Each finding below was checked against the code or the installed SDKs before it was acted on.

## Confirmed and fixed

| Severity | Where | Problem | Fix |
|---|---|---|---|
| medium | `backend/ridedesk/adapters/registry.py` (security) | `vertexai=False` did not stop `GOOGLE_GEMINI_BASE_URL` (read in google-genai `_base_url.py`) or `OPENAI_BASE_URL` from sending the key and prompts to another host. | Both clients now get a fixed base URL. Tests check it, including one with `OPENAI_BASE_URL` set. |
| medium | `docs/deploy.md`, `README.md` (security) | Widget booking requests go to the model, so a public demo on a free Gemini key could send real visitors' details to Google. | New "A public demo on a free Gemini key" section: keep the widget off real sites and tell visitors not to enter real details. |
| medium | `backend/ridedesk/adapters/llm_openai.py` (correctness) | `openai.APIResponseValidationError` was not caught, so it escaped as a 500 with no `ai_calls` row. | A final `openai.APIError` catch maps it to `error`. Tested. |
| medium | `backend/ridedesk/adapters/llm_google.py` (correctness) | `errors.UnknownApiResponseError` and httpx `RequestError`s that are not `TransportError` (such as `DecodingError`) escaped. | Caught and mapped to `error`. Tested. |
| medium | `.github/workflows/evals.yml` (correctness, regressions, security) | A bare input such as `claude-sonnet-5-5` became the provider name, and a newline in the input could add output lines. | A `case` check: known prefix, bare means anthropic, anything else fails with a message. Checked with 9 sample inputs. |
| medium | `backend/ridedesk/settings.py` (regressions, correctness) | The validator rewrote `llm_model`, so the same values could not validate twice. | The validator only checks. A new `llm_model_name` property gives the bare name. Tested by re-validating from `model_dump()`. |
| low | `llm_openai.py` (correctness) | OpenAI 408 and 504 were `error`, while Gemini's are `timeout`. | Both map to `timeout` now. Tested. |
| low | `docs/deploy.md` (regressions, requirements) | The `gcloud` commands only covered the Anthropic secret. | New "Another model provider" note lists the three things to change. |

## Unproven, settled by the live Gemini run

- Gemini's `model_version` may carry a suffix, which would make the cost null (`llm_google.py`, AI log cost).
- Gemini may reject keywords in the raw Pydantic schema (`$defs`, `anyOf` with null).
- A bad Gemini key may not come back as 400 `API_KEY_INVALID`.
- Gemini's default thinking might push calls toward the 20 s timeout. No `thinking_config` is set, because an unsupported value would fail every call.

## Deferred (low)

- Neither new adapter closes its SDK client. `AnthropicLlm` has the same gap already, so a fix belongs to all three at once.
- `google.genai` and `openai` are imported when the module loads, even on the mock. That adds cold start time only.
- `httpx2` is imported directly but only arrives through the SDKs. It is pinned in `uv.lock`.
- `tests/test_ai_calls.py` imports helpers from `tests/test_llm_google.py`.

## Rejected

- Error messages built from `error.status` and `error.code` could one day carry body text. Today they are short enum codes, and the reviewer judged this acceptable.
- The OpenAI contract model `gpt-5-mini` is unverified. It is listed on OpenAI's all-models page (https://developers.openai.com/api/docs/models/all, checked 2026-12-09).
