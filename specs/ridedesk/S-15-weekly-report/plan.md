# S-15 plan: Weekly report

## Status

**State:** done, in review
**Updated:** 2026-12-03
**Now:** PR [#16](https://github.com/MalTarDesigns/ridedesk/pull/16) open against `feat/s-14-reminders` (final head 468a000, PR #15).
**Done:** Tasks 1 to 7, and the rebase work: rides per driver joins `drivers` for the name, card payments and Stripe refunds (S-13, seeded with their `idempotency_key` and `currency` as the webhook records them) net out under collected by method, estimated revenue carries S-6's owner price through `booking_total()`, and response time is tested with S-8 approvals and S-6 phone bookings, seeded and through the real endpoints. S-12's `part_paid` status and S-13's payment flags need no change: the report reads payments rows and booking statuses, not payment status or flags. The Report tab joins the nav (List, Calendar, Inbox, Report, Settings); the tabs are compact below the md breakpoint so all five fit at 375px. Verify green: ruff, ruff format, mypy strict, pytest 978 passed and 15 skipped (live provider runs that need keys), `tmp/s15-backend-checks.txt`. Frontend lint, format, unit tests (212 and 29) and both builds (`tmp/s15-frontend-checks.txt`). Playwright 17 passed on a fresh database and backend (`tmp/s15-e2e.txt`), screenshots `tmp/s15-report.png`, `s15-summary-unavailable.png` and `s15-this-week.png`. One Alembic head, `s14_reminders`: S-15 adds no migration.
**Next:** Review and merge after PR #15.
**Blockers:** None.
**Notes:** No migration: the report reads tables that already exist. Estimated revenue is the one number summed in Python, over the rows of one plain query, because `booking_total()` decides what a booking is worth. The number check reads digits only, so the prompt asks for digits; a number written as a word would pass the check. Driver names reach the summary prompt; they are the business's own staff, not customer text.

Decided now, built later:
- Rides per driver groups on `bookings.driver_id` and joins `drivers` for the name (done at the rebase onto S-7).
- Estimated revenue sums `booking_total()` over the week's bookings, so S-6's owner price flows into the report through that one function with no change here.
- S-16 (PDF export) calls `weekly_report()` in `ridedesk/reports.py` and renders the `WeeklyReport` it returns, so the PDF and the screen show the same numbers by construction.
- The summary is generated on request and not stored. Each tap on "Write a summary" is one model call, logged to `ai_calls`. Caching it is a later decision if the cost shows up in S-17's call log.

## Approach

**1. The week.** `?week=YYYY-Www` is an ISO week, read in the business timezone. It runs from Monday 00:00 local to the next Monday 00:00 local, each converted to UTC on its own date, so a week that crosses a DST change is 167 or 169 hours long and no booking near midnight lands in the wrong week. Without `week`, the report is for the week that contains the current local date. A malformed or impossible week (`2026-W54`) is a 422 on `week`.

**2. What each number counts.** Each is one plain SQL query, scoped by `business_id`:

| Number | Counts |
|---|---|
| Bookings, by source | Bookings with pickup in the week whose status is `requested` or `confirmed` (the rides on the books); declined and cancelled are left out |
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

## Review changes

From the review of PR #16 (no blockers, two medium findings, items 1 and 2):

1. **Number check on values.** The allowed numbers come from the numeric values of the facts (ints, decimals and numeric strings), not from the serialized text, and ISO dates are stripped from the summary first. A summary saying "6 bookings" for a real 5 in the week ending 2026-12-06 is now dropped. Verify: `test_a_number_found_only_inside_a_date_is_invented`.
2. **Week links stay on screen.** The week bar renders outside the loading, error and done states from the last loaded report, so Prev and Next, and the focus on them, survive a week change. Verify: `keeps the week links, and the focus on them, while the next week loads`.
3. **Week parsing.** `re.fullmatch` with `[0-9]`, years 2000 to 2100, label `{year:04d}`. `0001-W01`, `9999-W52`, full-width digits and a trailing newline are 422. Verify: `test_a_malformed_or_impossible_week_is_refused`, `test_a_bad_week_is_a_422_on_week`.
4. **Summary button stays.** It is always rendered (`disabledInteractive` while writing) and reads "Write again" once a summary is shown, so focus does not drop to the page. Verify: `shows the summary when the AI writes one, and keeps the focus on the button`.
5. **What counts, in the README.** Requested and confirmed bookings count; declined and cancelled do not.
6. **One currency.** Collected totals only add rows in `pricing.currency`. Verify: a EUR row in the seeded week leaves every total unchanged (`test_every_number_in_a_seeded_week`).
7. **Refunds per method.** Each method carries `refunded`, a positive figure, in the report and in the facts. Verify: the seeded test and `test_the_facts_carry_response_time_in_minutes_and_driver_names_not_ids`.
8. **No repeat model calls.** Asking again for an unchanged week reuses the newest `weekly_summary` call in `ai_calls` with the same prompt whose summary passes the check; a changed report or a dropped summary makes a new call. Chosen over a throttle because it costs nothing and needs no new state. Verify: `test_the_same_week_reuses_its_last_summary_without_a_new_call`, `test_a_changed_report_gets_a_new_summary`, `test_a_dropped_summary_is_not_reused`.
9. **Revenue reads two columns.** `load_only(owner_price, quote_total)`, still through `booking_total()`.
10. **Spring DST.** `test_the_week_boundaries_hold_across_the_spring_change` mirrors the autumn test for 2027-W10.

The report e2e also tries a later hour when another spec's random booking holds the Tuesday slot.

Rebased onto the final S-14 (468a000): one Alembic head, `s14_reminders`. Rerun on a fresh database and a freshly started backend: pytest 978 passed and 15 skipped, frontend 212 and 29 unit tests, Playwright 17 passed.

