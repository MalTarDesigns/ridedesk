# Tasks: model agnostic LLM layer

Spec: `spec.md`. Design: `design.md`. All tasks run in the main session, in order: they share `settings.py`, `registry.py` and the registry guard test, so none can run in parallel.

| # | Task | Covers | Agent |
|---|---|---|---|
| 1 | Add `google-genai` and `openai` with `uv add`, check imports and mypy | setup | main |
| 2 | Settings: `LlmProvider` Literal, `gemini_api_key`, `openai_api_key`, prefix validator; rename `_since` to `elapsed_ms`; settings tests for every config row | AC-1, AC-3, AC-4, AC-6 | main |
| 3 | `GeminiLlm` in `adapters/llm_google.py`, `google_llm` factory, registry entry, Literal value; fake client tests for status mapping, usage with thinking tokens, refusal, truncation, invalid output, timeout in ms, no retries, missing key | AC-2, AC-5, AC-7, AC-8, AC-9, AC-11 | main |
| 4 | `OpenAiLlm` in `adapters/llm_openai.py`, `openai_llm` factory, registry entry, Literal value; the same tests | AC-2, AC-5, AC-7, AC-8, AC-9, AC-11 | main |
| 5 | Gemini prices in `ai_calls.py` and a cost test; per-provider contract models in `tests/contracts/conftest.py` | AC-10, AC-12 | main |
| 6 | Live check of Gemini with a free key: contract tests, `model_version` equals the price key, bad key gives `config_error` | AC-2, AC-8, AC-9, AC-12 | **skipped by the user's choice on 2026-12-09.** No key was available. The live parts of these criteria stay unverified |
| 7 | Evals workflow: provider from the model prefix, matching secret only, input read through `env` | AC-13 | main |
| 8 | Docs: `docs/design-decisions.md`, `.env.example`, README, `docs/testing-guide.md`, `docs/demo-script.md`, `docs/deploy.md` | AC-14 | main |
| 9 | Gate: `ruff check`, `ruff format --check`, `mypy`, `pytest` with no keys | AC-3 | main |

## Coverage

Every criterion AC-1 to AC-14 maps to at least one task. None are out of scope. The live provider evidence for AC-2, AC-8, AC-9 and AC-12 is unverified, because task 6 was skipped.

## Out of scope (from the spec)

Setting the Gemini key on the live deploy (a separate Ops run), and triggering the paid evals.
