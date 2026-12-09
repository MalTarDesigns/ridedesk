# Spec: model agnostic LLM layer, with Gemini free tier for the demo

Issue: #29

## Status

**State:** done
**Updated:** 2026-12-09
**Now:** Draft PR #30 open with proof, waiting for review.
**Done:** All tasks except 6. Four-lens review plus a re-review of the fixes (review.md). ruff, mypy and the full suite green with no keys: 1194 passed, 21 skipped.
**Next:** Live Gemini check with a free key (`RIDEDESK_GEMINI_API_KEY=... uv run pytest tests/contracts -k google`), then mark the PR ready. Setting the key on the live deploy is a separate Ops run.
**Blockers:** None.
**Notes:** The user picked the Google Gemini free tier as the provider the public demo runs on. The whole of #29 ships in this one change, not only the Gemini piece.

## Context

RideDesk uses a language model for four jobs: reading a free text request into booking fields (intake parsing), drafting a reply for an unusual online request, suggesting flags, and writing the optional weekly summary. Today the only real model is Claude, through `AnthropicLlm` in `backend/ridedesk/adapters/llm.py`. No Anthropic key exists for the project, so the demo runs on the mock model. With the mock, every AI call fails and each feature takes its fallback path. The demo cannot show the AI at all.

The goal is to let the public demo run real AI at no cost, on the Google Gemini free tier, and to do it by making the LLM layer work with any major provider, as issue #29 asks. Claude stays one option and stays the default model name for paid use. The mock stays the default provider, so tests and local runs need no keys.

## Grooming synthesis

- **Goal:** the provider and model are picked by environment variables only. Anthropic, Gemini and OpenAI all work. The demo runs on a Gemini free tier key.
- **Success:** a demo deploy with only a Gemini key set parses a quick-add note into the booking form, drafts inbox replies, suggests flags and writes the weekly summary, and each call shows in the AI log with tokens.
- **Constraints:** the `LlmClient` interface, `LlmResult`, `LlmError`, the `LlmStatus` values, `parse_reply` and `MockLlm` keep their current shape, because every caller and test depends on them. Each attempt stays one HTTP request (no hidden retries in an SDK), because each attempt is one `ai_calls` row. No prompt changes per provider.
- **Failure modes:** the free tier has low request limits, so a busy public demo will hit them. A limit hit must look like any other `rate_limited` failure: logged, and the feature falls back. A model that a provider renames or retires must fail as a config error, not as a crash.
- **Shaky assumption, data use:** Google may use prompts sent on the free tier to improve its products. The public demo only holds made up sample data, so this is acceptable there. Real customer data must not go through a free tier key. This spec does not try to detect a free tier key (the key looks the same either way). It is written down in the docs instead.
- **Shaky assumption, cost on the free tier:** the free tier charges nothing, but the AI log's cost column is meant to show what a call costs on a paid plan, so cost per booking can be judged. The log records the paid list price for Gemini models, as it does for Claude.

## User stories

1. As the developer running the public demo, I set a Gemini key and a model name, and every AI feature works with real output, at no cost.
2. As the developer, I switch the same deploy to Claude or OpenAI by changing environment variables, with no code change.
3. As the owner, when the AI provider fails or hits its limit, I see the same fallback I see today, whatever the provider is.
4. As the developer, I run the eval set against any provider, so I can compare models on the same 30 cases.

## Acceptance criteria

- **AC-1:** THE SYSTEM SHALL pick the LLM provider and model from environment variables, in the form `RIDEDESK_LLM_MODEL=<provider>:<model>` (for example `anthropic:claude-sonnet-5-5`, `google:gemini-3.5-flash-lite` or `openai:<model>`), with no code change to switch.
- **AC-2:** THE SYSTEM SHALL support at least the `anthropic`, `google` (Gemini) and `openai` providers, each with its own key variable (`RIDEDESK_ANTHROPIC_API_KEY`, `RIDEDESK_GEMINI_API_KEY`, `RIDEDESK_OPENAI_API_KEY`).
- **AC-3:** WHILE `RIDEDESK_LLM_PROVIDER` is `mock` (the default) THE SYSTEM SHALL use `MockLlm` and need no key, and the whole test suite SHALL pass with no keys set.
- **AC-4:** IF a deploy still sets the old form, `RIDEDESK_LLM_PROVIDER=anthropic` with a bare model name such as `claude-sonnet-5-5`, THEN THE SYSTEM SHALL keep calling Claude as it does today.
- **AC-5:** IF the key for the chosen provider is missing or empty THEN THE SYSTEM SHALL refuse to start the LLM adapter with a message naming the variable to set, and the contract tests SHALL skip that provider.
- **AC-6:** IF `RIDEDESK_LLM_MODEL` names an unknown provider prefix THEN THE SYSTEM SHALL refuse to start with a message listing the supported providers.
- **AC-7:** WHEN any provider returns a reply THE SYSTEM SHALL validate it with `parse_reply` against the requested schema, and a reply that does not fit SHALL raise `LlmError` with status `invalid_output`, carrying the raw text and token counts.
- **AC-8:** WHEN a provider call fails THE SYSTEM SHALL map the failure onto the existing `LlmStatus` values: timeout to `timeout`, rate limit or quota exhausted to `rate_limited`, bad or missing key, no permission or unknown model to `config_error`, a malformed request to `bad_request`, a safety or content block to `refused`, a reply cut off at the token limit to `truncated`, and anything else to `error`. Retry behavior in the callers SHALL not change.
- **AC-9:** WHEN a call to any provider finishes, whether it succeeds or fails after a reply came back, THE SYSTEM SHALL write the model name, input and output tokens and latency to the AI call log, and the cost when the model has a known price.
- **AC-10:** THE SYSTEM SHALL know the price of the Gemini models the docs recommend, so their calls log a cost. A model with no known price SHALL log a null cost, as today, never a wrong one.
- **AC-11:** THE SYSTEM SHALL make exactly one HTTP request per `complete_json` call, with no retries hidden inside a provider SDK, and SHALL bound each call by `RIDEDESK_LLM_TIMEOUT_SECONDS`.
- **AC-12:** THE SYSTEM SHALL run the LLM contract tests in `backend/tests/contracts/test_llm_contract.py` against every provider whose key is set, and skip the rest.
- **AC-13:** THE SYSTEM SHALL let the Evals workflow run against any supported provider, picked by its `model` input in the `<provider>:<model>` form, with the matching key taken from a repository secret.
- **AC-14:** `docs/design-decisions.md`, `.env.example` (repo root), the README, `docs/testing-guide.md`, `docs/demo-script.md` and `docs/deploy.md` SHALL describe the provider choice, how to run the demo on the Gemini free tier, and the warning that free tier prompts may be used by the provider, so only sample data goes through a free key.

## What shipped against this spec

Every criterion is in the code. The live provider evidence for AC-2, AC-8, AC-9 and AC-12 is unverified: the live Gemini check (task 6) was skipped because no key was available. Added after review: fixed base URLs for Gemini and OpenAI, and the public demo widget warning in `docs/deploy.md`.

## Out of scope

- Changing prompts per provider, or picking a new default paid model. Claude stays the default model name until evals say otherwise.
- Setting the Gemini key or any variable on the live deploy. That is an action on a live hosting system, a separate Ops run after this change merges.
- Running the paid evals. The workflow is made able to run them, it is not triggered here.
- Detecting whether a key is free tier or paid.
- Providers beyond Anthropic, Gemini and OpenAI. The design should make another one a small addition, but none is added now.
