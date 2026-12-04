# Plan: sample data and a testing guide

## Status

**State:** in progress
**Updated:** 2026-12-04
**Now:** Opening the PR.
**Done:** Tasks 1 to 5. `seed-demo --sample-data` built test-first and loaded into the local database (16 bookings, 4 drivers, 9 payments, 1 pending reminder, 1 confirmation, 3 mock AI calls, last week's report checked live). `create_due_reminders` gained a keyword-only `business_id`, so the seed touches only the demo business. `docs/testing-guide.md` written, README and `docs/demo-script.md` updated. Code review: round 1 found 1 high, 2 medium and 9 low findings, all fixed except L6 and L7 (harmless, left on purpose); round 2 verdict ready.
**Next:** CI and proof on the PR, then merge on approval.
**Blockers:** None.
**Notes:** Review round 1: the command refuses to run unless email, SMS, payments and maps are mocks and the environment is not production, so made-up customers are never contacted. Claude may be real. Every path that creates or approves a booking refuses a pickup time in the past (`assessment.py:65`, reused by `inbox.approve`). The weekly report filters rides by `pickup_at` in the business's local week, so last week's rides can only exist as rows written directly. Those rows still get their quote and flags from the real `quote_trip` and `evaluate_flags`, and their timestamps are set explicitly. The command's help says so.

## Goal

A tester runs one command and finds every dashboard screen populated with data that behaves like real use. A guide then explains how RideDesk works and walks through testing each feature against that data, with the expected result for each step.

## What the sample data contains

Everything is for the demo business (`car_service` vertical, America/New_York). Every customer name is new, so none clashes with the e2e tests (`Ada`, `Grace` and `Alan` are taken), and no booking falls in a slot or week the e2e tests use.

| Screen | Sample data | Made by |
|---|---|---|
| Drivers | 4 drivers: 3 active, 1 deactivated | Direct rows, matching the add-driver endpoint |
| Inbox | 3 online requests: a plain airport transfer, a large group late at night (raises the large-group and after-hours flags, and gets a drafted reply, because large group counts as unusual in the config), and a wedding with special requests (marked unusual, with a drafted reply) | `assess_request`, then the calendar hold, the same as the online booking endpoint |
| Bookings, declined | 1 declined online request | `inbox.decline` |
| Bookings, upcoming | A phone booking tomorrow with no driver (shows the no-driver warning and gets a pending reminder). A phone booking in 3 days with a driver and a 25% Zelle deposit. A phone booking next week where the owner set his own price, paid in full in cash | `assess_request` plus `hold_and_commit`, driver assignment, `record_payment`, `create_due_reminders` |
| Approved online request | 1 online request approved in the sample run, with its confirmation message (mock email) | `inbox.approve`, then the confirmation send |
| Weekly report, last week | 8 rides across 5 days, mixed trip types, payment methods and sources. Online rides have response times from 9 minutes to 3 hours. One is unpaid | Direct rows, validated, priced and flagged by `assess_request` run as of their own booking time, with `created_at`, `approved_at`, `first_response_at` and payment dates set inside last week |
| AI call log | The two drafted replies (large group and wedding), plus one quick-add parse | The real `draft_suggestion` and `parse_intake` paths, answered by the mock model. Rows show model `mock`, so they never pass as real Claude calls |

Not included: a cancelled ride. The app never writes `CANCELLED`, so the seed would be its only writer.

## How the command works

- `seed-demo --sample-data` adds the data after creating the business and owner. Without the flag, `seed-demo` behaves exactly as it does today. CI runs it without the flag (`ci.yml:127`).
- It also works on a demo business that already exists, so an existing local database can get the data. It adds data only when the demo business has no bookings and no drivers. Otherwise it reports "already has sample data" and changes nothing. A run that fails partway says the data is incomplete and points to the guide's "Resetting" section.
- It refuses to run, before writing anything, unless email, SMS, payments and maps are all mocks and the environment is not production, so made-up customers are never contacted and no paid lookups run. Claude may be real (`RIDEDESK_LLM_PROVIDER=anthropic`). With the defaults, no message leaves the process (the mock email and SMS keep an in-memory outbox) and no key is needed.

## The guide: `docs/testing-guide.md`

Written for a tester who has never seen the code:

1. **How RideDesk works.** The pieces (API, dashboard, widget, database), the life of a booking (online request, inbox, approval, confirmation, driver, payment, reminder, report), and where AI is used and where it deliberately is not.
2. **Running it.** With Docker or without, the seed command, and the login.
3. **AI on or off.** What each AI feature does with Claude, and its fallback without a key. How to turn on real Claude (`RIDEDESK_LLM_PROVIDER=anthropic` with `RIDEDESK_ANTHROPIC_API_KEY`), and that real calls cost money.
4. **What the sample data contains.** The table above, in plain words.
5. **Test walkthrough.** One section per screen: login, bookings list and calendar, quick-add and the manual form, inbox approve, edit and decline, drivers and the no-driver warning, settings, payments, reminders, the weekly report and PDF, the AI call log, and the booking widget. Each step gives the action and the expected result.
6. **Resetting.** How to start from a clean database.

The README's run steps (lines 86 and 96) gain `--sample-data` and a link to the guide.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/sample_data.py` | The sample data, built through the real functions |
| `backend/ridedesk/cli.py` | The `--sample-data` flag |
| `backend/ridedesk/api/v1/drivers.py` | Driver assignment moved into a small function in `drivers.py`, so the seed reuses it rather than copying it |
| `backend/tests/test_sample_data.py` | Tests |
| `docs/testing-guide.md` | The guide |
| `README.md` | Run steps and a link to the guide |

## Tasks

1. Tests first (they fail): the flag adds the drivers, the requests, the upcoming bookings and last week's rides. The inbox lists the 3 requests with the expected flags. The tomorrow ride needs a driver and has a pending reminder. Last week's report shows 8 rides with response times and revenue by method. A second run changes nothing. `seed-demo` without the flag adds no bookings.
2. Extract driver assignment into `drivers.py`, with the endpoint calling it. Existing driver tests stay green.
3. `sample_data.py` and the `--sample-data` flag, until the tests pass.
4. Run it against the local database, then check each screen through the API and the dashboard (screenshots into `tmp/`).
5. Write `docs/testing-guide.md` and update the README.
6. Verify (ruff, mypy, pytest, the frontend tests and e2e in CI), review by `maltar:code-reviewer`, then the PR with proof.
