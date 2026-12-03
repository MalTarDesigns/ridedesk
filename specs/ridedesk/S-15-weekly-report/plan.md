# S-15 plan: Weekly report

## Status

**State:** done, waiting for the rebase
**Updated:** 2026-12-03
**Now:** Branch `feat/s-15-weekly-report` is pushed, with no PR yet. It sits on `feat/s-12-manual-payments` (f8a4eab) and is rebased once the stories in front of it land.
**Done:** Tasks 1 to 7. Verify green: ruff, ruff format, mypy strict, pytest 476 passed and 10 skipped (the skips are live provider runs that need keys), `tmp/s15-backend-checks.txt`. Frontend lint, format, 64 unit tests and build green (`tmp/s15-frontend-checks.txt`). Playwright 3 passed at 375px against a seeded backend, with screenshots `tmp/s15-report.png`, `s15-summary-unavailable.png` and `s15-this-week.png`.
**Next:** At the rebase onto S-7: join `drivers` in `rides_per_driver` for the name, with a test. At the rebase onto S-6: nothing here, `booking_total()` carries the owner price.
**Blockers:** None.
**Notes:** The base has S-3 to S-5, S-11 and S-12, not S-6 to S-10. No migration: the report reads tables that already exist. Estimated revenue is the one number summed in Python, over the rows of one plain query, because `booking_total()` decides what a booking is worth. The number check reads digits only, so the prompt asks for digits; a number written as a word would pass the check.

Decided now, built later:
- Rides per driver groups on `bookings.driver_id`, which is on the table already. The `drivers` table arrives with S-7, so until the rebase each row carries the id and a null name. At the rebase onto S-7, `rides_per_driver` joins `drivers` for the name, with a test.
- Estimated revenue sums `booking_total()` over the week's bookings, so S-6's owner price flows into the report through that one function with no change here.
- S-16 (PDF export) calls `weekly_report()` in `ridedesk/reports.py` and renders the `WeeklyReport` it returns, so the PDF and the screen show the same numbers by construction.
- The summary is generated on request and not stored. Each tap on "Write a summary" is one model call, logged to `ai_calls`. Caching it is a later decision if the cost shows up in S-17's call log.

## Approach

**1. The week.** `?week=YYYY-Www` is an ISO week, read in the business timezone. It runs from Monday 00:00 local to the next Monday 00:00 local, each converted to UTC on its own date, so a week that crosses a DST change is 167 or 169 hours long and no booking near midnight lands in the wrong week. Without `week`, the report is for the week that contains the current local date. A malformed or impossible week (`2026-W54`) is a 422 on `week`.

**2. What each number counts.** Each is one plain SQL query, scoped by `business_id`:

| Number | Counts |
|---|---|
| Bookings, by source | Bookings with pickup in the week that are not declined or cancelled (the rides on the books) |
| Estimated revenue | `booking_total()` summed over those bookings; bookings with no price yet are counted separately as `unpriced` |
| Collected, by method | `payments` rows recorded in the week, payments less refunds, per method, plus the total |
| By trip type | Those bookings grouped on the `trip_type` form field, labelled from the config `trip_types`; a booking without one is "Not set" |
| Busiest days | Those bookings per local pickup date, all seven days, Monday first |
| Response time | Online bookings received in the week (`created_at`) that have a `first_response_at`: the average of the difference, in whole seconds; the online requests still waiting are counted too |
| Rides per driver | Those bookings grouped on `driver_id`, unassigned as its own row |

The response also carries the config's `reports.metrics`, the previous and next week, the dates the week covers, the timezone and the currency. The screen shows the sections the config lists.

**3. `weekly_report(session, business, config, monday) -> WeeklyReport`** in `ridedesk/reports.py`. One function, returning a Pydantic model that is the API response as is. S-16 reuses it.

**4. Endpoint.** `GET /v1/businesses/{id}/reports/weekly?week=` in `ridedesk/api/v1/reports.py`, owner only (`OwnedBusinessIdDep`), with a `get_now` dependency so tests pin "this week".

**5. AI summary (AC-3).** `POST /v1/businesses/{id}/reports/weekly/summary?week=` builds the same report, then asks the LLM adapter through `complete_logged` (purpose `weekly_summary`) for two or three plain sentences. The model sees only the computed numbers, keyed by metric and limited to the metrics the config lists, never a booking's fields or any customer text. The reply is kept only if every number in it appears in those facts (compared as decimals, so `560` matches `560.00`); otherwise it is dropped. A failed call, a reply that does not fit, or a dropped summary answers 200 with `summary: null` and `fallback: true`. The report endpoint never calls the model, so the report never waits on it and renders whatever the AI does.

**6. Report screen.** `/reports` in the dashboard, a third tab. Mobile first at 375px: a week bar (previous, the week's dates, next, all 44px targets) driven by the `week` query parameter so a week is linkable, then cards for each section. Money through the existing `formatMoney`, response time as hours and minutes. A "Write a summary" button above the numbers fills a summary card, or says the summary is unavailable, in a live region. Tokens only, no raw values.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/reports.py` | Week parsing and bounds, the queries, `weekly_report()` |
| `backend/ridedesk/report_summary.py` | Facts for the model, prompt, number check, `write_summary()` |
| `backend/ridedesk/api/v1/reports.py`, `api/v1/__init__.py` | The two endpoints |
| `backend/tests/test_reports.py`, `test_reports_api.py`, `test_report_summary.py` | Tests |
| `frontend/src/app/reports/*` | Types, API client, the screen and its unit tests |
| `frontend/src/app/app.routes.ts`, `shell/shell.ts` | Route and tab |
| `frontend/e2e/weekly-report.spec.ts` | Playwright at 375px |
| `README.md` | A Weekly report section and the endpoints |

## Tasks

1. Week parsing and bounds, test first, including both DST changes in New York. Verify: `pytest tests/test_reports.py -k week`.
2. The queries and `weekly_report()` against seeded bookings and payments with exact numbers, the DST week boundary, and a second business's data left out. Verify: `pytest tests/test_reports.py`.
3. Report endpoint: 401 without a session, 404 for another owner's business, 422 on a bad week, default week from the pinned clock. Verify: `pytest tests/test_reports_api.py`.
4. Summary: facts carry no customer text, the number check (keeps a faithful reply, drops an invented number), fallback on every failure, one `ai_calls` row with purpose `weekly_summary`. Verify: `pytest tests/test_report_summary.py`.
5. Frontend types, client and screen with unit tests (sections, week links, summary success and failure). Verify: lint, format, unit tests, build.
6. Playwright: the owner opens the report at 375px, moves between weeks, and asks for a summary that fails (mock adapter) while the numbers stay. Verify: `npx playwright test e2e/weekly-report.spec.ts`, screenshots `tmp/s15-*.png`.
7. README, backlog and plan status. Verify: ruff, ruff format, mypy strict and pytest all green.
