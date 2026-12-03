# S-17 plan: Evals and the AI call log viewer

## Status

**State:** in progress
**Updated:** 2026-12-03
**Now:** `feat/s-17-evals` sits on S-4 (`feat/s-4-intake-parser`, head `03eeded`, PR #4). The eval half (AC-1 to AC-3) is built and pushed; no PR yet.
**Done:** Plan, tasks 1 to 5. Verify green: ruff, ruff format, mypy strict, pytest 260 passed and 2 skipped (the live Anthropic contract tests, no key), 26 of them in `test_evals.py`. A mock run prints the full report with every call falling back (`tmp/s17-mock-run.txt`).
**Next:** The AI call log screen (AC-4) once S-5's Angular app lands, then the PR against `feat/s-4-intake-parser`. The README results table after the first workflow run with a key.
**Blockers:** No Anthropic API key yet (see `project.md`, Needs from people), so the README holds no results table. Every test uses the mock.
**Notes:** The samples live in `backend/evals/`, not at the repo root: the uv project, the Docker build context and the tests all sit in `backend/`, and the tests check the samples against the vertical's form, so they must be readable from there.

Decided while building:
- Free-text notes are not scored: they have no single right wording.
- A sample can list several accepted answers for text that is fairly written more than one way ("JFK T4", "JFK Terminal 4"). Text and addresses match when every expected word is present, so a parse that adds the city still counts.
- `missing` in a sample is exactly the required fields it does not expect, and a test enforces that, so a perfect parse scores 100% on the missing list.

Decided now, built later:
- The AI call log screen (S-17.AC-4): after S-5 lands the Angular app, on this branch.
- The first results table in the README: once an Anthropic key exists, from a manual run of the eval workflow.
- No pass threshold. The evals measure, they do not gate a merge; a threshold needs real numbers first.

## Approach

**1. Samples as data.** `backend/evals/car_service.yaml` names its vertical, a fixed `now` and the timezone, so "tomorrow" and "next Fri" resolve the same way on every run. It holds 30 samples, each with an id, tags (shorthand, typos, relative dates, missing fields, multiple stops, price or payment mentioned, spam), the text, the expected fields and the expected `missing` list. Expected datetimes are local times in the file's timezone. A test checks that every expected value is valid for its form field, that `missing` lists only required fields the sample does not expect, and that every tag from the acceptance criteria is covered.

**2. Scoring is plain code with fixed rules.** `ridedesk/evals.py`, generic over verticals (the core never names one):

| Field type | Equal when |
|---|---|
| datetime | Same instant, with a naive value read in the samples' timezone |
| number | Same number (`4`, `4.0` and `"4"` match) |
| select, email | Same text, ignoring case and outer spaces |
| phone | Same digits |
| text, address | Same words, ignoring case, punctuation and spacing |
| textarea | Both present or both absent (free notes have no single right wording) |

A field is scored on a sample when either side has it, so an optional field that is absent on both sides does not pad the accuracy. A sample's `missing` list is right when it holds the same keys. Overall accuracy counts every scored field once.

**3. The runner uses the real service.** `uv run python -m ridedesk.evals evals/car_service.yaml` loads the vertical config, builds the LLM from settings (`RIDEDESK_LLM_PROVIDER`, mock by default) and calls `parse_intake` for each sample, exactly as the endpoint does. No database is needed: the `ai_calls` rows go to a session with no connection that is never flushed, and the runner reads them back for tokens, latency and cost. It prints the per-field table in Markdown (ready for the README), the totals, and each miss with expected and actual values. With the mock, every call falls back, so the run works and scores low.

**4. Manual workflow.** `.github/workflows/evals.yml` runs on `workflow_dispatch` only, with the key from the `ANTHROPIC_API_KEY` repo secret and an optional model input, and writes the output to the job summary.

## Files

| Path | What |
|---|---|
| `backend/evals/car_service.yaml` | The 30 samples |
| `backend/ridedesk/evals.py` | Sample loading, scoring, the runner and its report |
| `backend/tests/test_evals.py` | Scoring rules, the samples file check, a mock run end to end |
| `.github/workflows/evals.yml` | Manual eval run |
| `README.md` | "Evals" section with how to run them, and an "Eval results" placeholder |

## Tasks

1. Scoring rules (test first). Verify: unit tests for dates across offsets, case, numbers, phones, words, notes, and fields absent on both sides.
2. The 30 samples and the samples file check. Verify: pytest.
3. The runner and report. Verify: a test runs it with a scripted mock that answers every sample correctly (100%) and with the bare mock (falls back, still prints the table); a manual mock run saved to `tmp/s17-mock-run.txt`.
4. The manual workflow. Verify: the YAML parses and triggers on `workflow_dispatch` only.
5. README. Verify: ruff, ruff format, mypy strict and pytest all green.

## Verify

- Locally: ruff, ruff format, mypy strict and pytest all green against the shared Postgres cluster.
- No test needs an API key: `RIDEDESK_ANTHROPIC_API_KEY` unset during the run.
