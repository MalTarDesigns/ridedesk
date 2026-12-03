# S-17 plan: Evals and the AI call log viewer

## Status

**State:** in review
**Updated:** 2026-12-03
**Now:** `feat/s-17-evals` sits on S-16 (`feat/s-16-report-pdf`, head `256b500`, PR #17, final). PR #18 is open against it: https://github.com/MalTarDesigns/ridedesk/pull/18. Review round 1 is fixed (see Review changes). No migration: one Alembic head (`s14_reminders`).
**Done:** Plan, tasks 1 to 9, review round 1. Verify green: ruff, ruff format, mypy strict, pytest 1080 passed and 15 skipped (live provider contract tests without keys). Frontend: lint, Prettier, 232 dashboard and 29 widget unit tests, both builds. Playwright: all 18 specs pass with four workers on a fresh database and a freshly started backend (`tmp/s17-e2e.txt`). Screenshots `tmp/s17-list.png`, `tmp/s17-filtered.png`, `tmp/s17-detail.png`. Mock eval run: `tmp/s17-mock-run.txt`.
**Next:** CI on the PR, then merge in stack order. The README results table after the first workflow run with a key.
**Blockers:** No Anthropic API key yet (see `project.md`, Needs from people), so the README holds no results table. Every test uses the mock.
**Notes:** The samples live in `backend/evals/`, not at the repo root: the uv project, the Docker build context and the tests all sit in `backend/`, and the tests check the samples against the vertical's form, so they must be readable from there.

Decided while building:
- The AI log is a section under Settings (`/settings/ai-log`), not a sixth top-level tab: five tabs already fill 375px, and the log is an owner tool used now and then, like the driver list. Its filters and page live in the query string, so Back returns to the same page.
- The purpose filter lists the three purposes the backend logs today (`intake_parse`, `inbox_suggestion`, `weekly_summary`); an unknown purpose is still listed by its key.
- Free-text notes are not scored: they have no single right wording.
- A sample can list several accepted answers for text that is fairly written more than one way ("JFK T4", "JFK Terminal 4"). Text and addresses match on the expected words in order plus a short tail, so a parse that adds the city still counts but a different address does not.
- A sample's `unclear` list holds fields the text mentions but leaves ambiguous; its `missing` list is exactly the required fields that are neither expected nor unclear. A test enforces that, so a perfect parse scores 100% on both lists.

- `login-and-list.spec.ts` (S-5's spec) was flaky under four workers. Cause: it read the month heading right after clicking the Calendar tab, while the calendar's lazy chunk was still loading, so it read the list's "Upcoming bookings" heading, paged to the next month and never found the booked day. A probe that slows script loads reproduces it every time (`tmp/s17-calendar-race-probe.txt`). The test now waits for the calendar's own controls first.

Review changes (PR #18, round 1):
- The invented-field test, lost in a rebase, is back, with a check that a wrong missing list is a miss of its own.
- Samples may expect an `unclear` list, scored separately from `missing`; `vague-vehicle` ("a nice car") now expects the vehicle as unclear, not missing.
- Every residential address in the samples is invented. Public places (hotels, restaurants, stations, airports, office towers) stay.
- Phones match on the last 10 digits of a North American number. Text and addresses match on the expected words in order plus at most four extra words.
- The API caps `offset` at 1,000,000 (422 above). The detail no longer sets its own `Cache-Control`; S-16's middleware sends `private, no-store` on every owner route, and the test checks it.
- The workflow gives the key and model to the eval step only, checks out without persisted credentials, falls back to `claude-sonnet-5-5` when the model input is empty, and runs one at a time.
- The screen sends only known statuses, reads `offset` as a whole number from 0 to 1,000,000, keeps the filters on "Back to the AI log", and marks each prompt block as a labelled region. The e2e test filters before it looks for its card.

Decided now, built later:
- Retention of `ai_calls` input and output (deferred from S-4): they hold customer names, phone numbers and addresses, so a scheduled job should purge or redact `input` and `output` after a set number of days (a setting, for example `RIDEDESK_AI_CALL_RETENTION_DAYS`), keeping the tokens, latency, cost and status for cost reporting. Not built here; it needs a job runner, which no story has added yet.
- A composite index on `(business_id, created_at)` for the newest-first list: the `business_id` index is enough at one business's volume.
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
| phone | Same digits, with the leading 1 of an 11-digit North American number dropped |
| text, address | The expected words in order, ignoring case and punctuation, then at most four extra words (city, state, ZIP) |
| textarea | Not scored: free notes have no single right wording |

A field is scored on a sample when either side has it, so an optional field that is absent on both sides does not pad the accuracy. A sample's `missing` list and its `unclear` list are each right when they hold the same keys as expected, and each is scored on its own. Overall accuracy counts every scored field once.

**3. The runner uses the real service.** `uv run python -m ridedesk.evals evals/car_service.yaml` loads the vertical config, builds the LLM from settings (`RIDEDESK_LLM_PROVIDER`, mock by default) and calls `parse_intake` for each sample, exactly as the endpoint does. No database is needed: the `ai_calls` rows go to a session with no connection that is never flushed, and the runner reads them back for tokens, latency and cost. It prints the per-field table in Markdown (ready for the README), the totals, and each miss with expected and actual values. With the mock, every call falls back, so the run works and scores low.

**4. Manual workflow.** `.github/workflows/evals.yml` runs on `workflow_dispatch` only, with the key from the `ANTHROPIC_API_KEY` repo secret and an optional model input, and writes the output to the job summary.

**5. AI call log API (AC-4).** `ridedesk/api/v1/ai_calls.py`, owner-only like the other dashboard routes (401 without a session, 404 for another business):

- `GET /v1/businesses/{id}/ai-calls?purpose=&status=&limit=&offset=`: newest first (`created_at`, then `id`), `limit` 1 to 100 (default 20), `offset` 0 to 1,000,000, with the `total` that matches the filters, so the screen can page. Each item has purpose, status, model, tokens, latency and cost, but no prompt or reply: the list never carries customer details.
- `GET /v1/businesses/{id}/ai-calls/{call_id}`: the same plus `input` (system and user prompts), `output` (the raw reply) and `error`. Another business's call is a 404. Both answers carry `Cache-Control: private, no-store` from S-16's owner-route middleware, since the detail holds customer details.
- An unknown `status` filter is a 422 (the statuses are a fixed list); `purpose` is free text, since each feature names its own.
- Input and output are never logged; nothing on these routes logs a body.

**6. AI call log screen (AC-4).** An "AI log" section under Settings, Angular Material, mobile first at 375px, tokens only:

- The list: one card per call with purpose, status, model, tokens in and out, latency and cost. A null cost shows "unknown" (the model is not in the price table, or no reply came back). Filters for purpose and status, and Newer and Older buttons with "21 to 40 of 45".
- The detail: the same facts, the error if any, and the system prompt, user prompt and reply in scrollable, wrapped blocks.

## Files

| Path | What |
|---|---|
| `backend/evals/car_service.yaml` | The 30 samples |
| `backend/ridedesk/evals.py` | Sample loading, scoring, the runner and its report |
| `backend/tests/test_evals.py` | Scoring rules, the samples file check, a mock run end to end |
| `.github/workflows/evals.yml` | Manual eval run |
| `README.md` | "Evals" section with how to run them, and an "Eval results" placeholder; the AI log in the Dashboard section |
| `backend/ridedesk/api/v1/ai_calls.py`, `backend/tests/test_ai_calls_api.py` | The log endpoints and their tests |
| `frontend/src/app/ai-calls/` | API client, list and detail screens, their unit tests |
| `frontend/e2e/ai-calls.spec.ts` | Playwright: a logged call shows in the list and its detail |

## Tasks

1. Scoring rules (test first). Verify: unit tests for dates across offsets, case, numbers, phones, words, notes, and fields absent on both sides.
2. The 30 samples and the samples file check. Verify: pytest.
3. The runner and report. Verify: a test runs it with a scripted mock that answers every sample correctly (100%) and with the bare mock (falls back, still prints the table); a manual mock run saved to `tmp/s17-mock-run.txt`.
4. The manual workflow. Verify: the YAML parses and triggers on `workflow_dispatch` only.
5. README. Verify: ruff, ruff format, mypy strict and pytest all green.
6. The log endpoints (test first). Verify: API tests for 401, 404 for another business's list and call, newest first, paging with `total`, both filters, a 422 for an unknown status, and no prompt or reply in the list.
7. The list and detail screens with unit tests. Verify: `npm run lint`, `npm test`, `npm run build`, `npm run format:check`.
8. Playwright at 375px: parse a request through the API (the mock logs a failed call), find it in the list, open it, see the prompt. Verify: `npm run e2e` green, 375px screenshots in `tmp/s17-*.png`.
9. README and plan status. Verify: every check green again.

## Verify

- Locally: ruff, ruff format, mypy strict and pytest all green against the shared Postgres cluster.
- No test needs an API key: `RIDEDESK_ANTHROPIC_API_KEY` unset during the run.
