# S-8 plan: Online request inbox and approval gate

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** Rebased onto `feat/s-7-drivers` (`bfed280`, PR #8). PR #9 open against it: https://github.com/MalTarDesigns/ridedesk/pull/9
**Done:** Tasks 1 to 9, the rebase work and the review changes below. Verify green: ruff, ruff format, mypy strict, pytest 614 passed and 10 skipped. Frontend lint, format, 159 unit tests, build, and Playwright 7 passed at 375px (`tmp/s8-e2e.txt`; screenshots `tmp/s8-inbox.png`, `tmp/s8-edit.png`, `tmp/s8-suggestion.png`, `tmp/s8-detail-messages.png`). Migration `s8_review` round-trips to `s7_drivers` and back. The gate test fails when decline also sends (`tmp/s8-gate-mutation.txt`); the concurrency test fails without the business lock; three hold tests fail without `hold_window` in `approve`.
**Next:** Merge after PR #8.
**Blockers:** None.
**Notes:** Built from S-5 in the parallel wave, then rebased once onto the final line (S-4, S-5, real adapters, S-11, S-6, S-7).

Done at the rebase:
- `s8_review` follows `s7_drivers`, one head.
- Suggestions call S-4's `ridedesk.ai_calls.complete_logged`, so every call is in `ai_calls`. Output that does not fit is tried once more, like the intake parser.
- After the confirmed booking commits, approval sends the customer's confirmation with S-11's `send_booking_confirmation`, through S-6's `send_confirmation_email` (made public for this), unless a `confirmation` message row already exists. A failed send does not undo the approval; the response carries `confirmation: {sent, problem}` with S-6's fixed wording, plus "a confirmation for this booking was already sent".
- `approve()` stores the re-checked window with `hold_window` on plain and edited approvals. Tests: `test_an_edited_pickup_moves_the_hold_in_the_database_calendar`, `test_a_request_saved_during_a_maps_outage_gets_its_real_window_on_approval`.
- The inbox preview is S-11's `render_message`, so it is exactly what approval sends (`test_the_inbox_preview_is_the_confirmation_approval_sends`).
- `create_booking` keeps S-6's behaviour (owner price, phone confirmation, the business lock only for calendar-holding statuses, `hold_window`), with checking, pricing, window and flags in the shared `assess_request`. The window helper moved to `assessment.trip_window` and the lock to `availability.lock_business`, used by both saves and approvals.
- The inbox no longer carries the form: the dashboard uses S-6's `GET .../booking-form`.
- Booking detail: approve, edit and decline for a `requested` booking (the inbox's `RequestActions` component), and a Messages section (S-11.AC-4) listing what was sent and when.

Still for later:
- Freeing the calendar when a confirmed booking is cancelled: whichever story adds cancelling. The mock calendar's event id is stored for it; the database calendar frees time by status.
- Declining sends nothing. A decline message would be its own template and story.
- The `request_received` template must never be sent automatically: it would reach the customer before approval and break S-8.AC-4.

## Review changes (PR #9)

1. The suggestion task holds no database connection while the model answers. It reads the prompt in one short session and closes it. The model calls add their `ai_calls` rows to a second session, which opens no connection until it commits them with `ai_suggestion`. The request's own session is closed before the task runs; FastAPI otherwise keeps it until the response is sent, which is after background tasks. Test: `test_no_database_connection_is_held_while_the_model_answers` (the pool has 0 connections checked out during the call).
2. The price filter now catches:
   - a currency code from a short list, plus the business's own, before or after a number ("USD 200", "CAD 150 all in", "USD200 total")
   - symbols after a number ("100$")
   - any spacing ("150  dollars")
   - number words with dollars or bucks ("a hundred dollars", "two hundred bucks")
   - bare numbers next to price words ("That will be 180 for the trip.", "It costs 95.", "The fare is 120.")
   - hourly rates ("85 per hour", "85/hr")

   It also runs on suggested flag reasons. It leans towards holding text back; the kept examples ("Terminal 4", "6 golf bags", "8 people at 9pm") stay. Tests: `test_a_draft_that_names_a_price_is_withheld_and_says_why`, `test_a_draft_without_a_price_is_kept`, `test_the_business_currency_counts_as_a_price`, `test_a_suggested_flag_whose_reason_names_a_price_is_dropped`.
3. Retry and logging tests:
   - an invalid reply then a good one gives `ready` with two `ai_calls` rows (`invalid_output`, `ok`), both with purpose `inbox_suggestion` and the booking's business, and another business sees none
   - a timeout is called once and not retried
4. The request actions manage focus. Opening the edit form focuses its heading, and opening the decline question focuses the question (both `tabindex="-1"`). Cancel and "Keep it" return focus to Edit or Decline. Specs in `request-actions.spec.ts`.
5. `availability.hold_and_commit` adds the calendar event, stores its id, commits, and takes the event back if the commit fails. Both confirm paths use it: phone bookings in `create_booking`, and approvals. Before this, phone bookings did not add an event, so the in-memory calendar did not see them. Tests: `test_a_phone_booking_holds_the_calendar_against_a_later_approval`, `test_a_hold_is_taken_back_when_the_commit_fails`.
6. Any unexpected error in the suggestion task is logged by type only and stores `unavailable` in a fresh session. Test: `test_an_unexpected_error_in_the_task_stores_unavailable_and_logs_the_type_only` (a RuntimeError that carries customer text; the log has the type, not the text).
7. Two taps on one request at once give one 200 and one 409, one confirmed booking, one message row and one email: `test_two_taps_on_one_request_at_once_confirm_it_once_and_send_one_message`.
8. `RequestActions.run` returns early while busy. A spec taps Approve twice before the screen updates and expects one request.
9. The booking detail screen moves focus to its heading after approve or decline.
10. `AiSuggestion.reply_withheld` is `"price"` when the draft was held back. The suggestion panel then says "The draft mentioned a price, so it was held back."
11. A plain approval stores the quote when the request was saved without one (the customer saw no price, so nothing is replaced). Test: `test_approving_a_request_saved_without_a_quote_stores_the_quote_it_now_gets`.

Verify: pytest 614 passed and 10 skipped. Frontend: 159 unit tests, lint, format and build pass, and Playwright 7 passed. The new tests failed before the fixes (`tmp/s8-review-red-*.txt`).

## Approach

**1. Status rules.** Only a `requested` booking can be acted on. Anything else is a 409 that names the current status, so a second tap or a second phone cannot approve twice (the row is locked while it changes).

| Action | New status | Timestamps |
|---|---|---|
| Approve | `confirmed` | `approved_at` now, `first_response_at` now if empty |
| Edit, then approve | `confirmed`, with the edited fields, quote and flags | same as approve |
| Decline | `declined` | `first_response_at` now if empty |

**2. Approval holds the calendar.** A `requested` booking does not block the calendar (S-3), so another booking may have taken the slot since. Approve works out the ride window again, asks the calendar adapter, answers 409 when it is taken, and otherwise adds the calendar event and stores its id on the booking. The re-check and the confirm run with the business row locked (`SELECT ... FOR UPDATE`), so two approvals for one slot at the same moment cannot both confirm; the booking row is locked too, so a second tap on the same request gets a 409.

**3. Edit then approve.** `POST .../approve` takes optional `fields`. When given, they are checked against the configured form, repriced and re-flagged exactly like a new request (the shared steps move out of `create_booking` into one `assess_request` function), then approved. A bad field is a 422 by field and nothing changes. Without `fields`, the stored quote and flags stay as the customer saw them.

**4. The gate.** The only message a request can produce before or at approval is the customer's confirmation, and only the approve endpoint sends it: after the booking is committed as confirmed, once per booking. A test checks the `messages` table and the mock email and SMS outboxes through every other path (a new request, an AI draft, the inbox, a bad edit, a decline, a refused approval), then that approval sends exactly one.

**5. AI suggestions, as suggestions.** A request is "unusual" when it matches the business's configured rules: `agent.unusual.flags` (rule-based flag keys) and `agent.unusual.free_text` (the customer wrote in a free-text field). For an unusual online request, a background task after the booking is saved asks the LLM for a draft reply and suggested flags, and stores them on the booking as `ai_suggestion`.

- The prompt gives the business's tone and instructions, and fences the customer's fields in `<request>` tags as data with an instruction to ignore instructions inside them (the S-4 pattern).
- Suggested flags must be keys from `agent.suggestable_flags`; anything else is dropped in code. The draft never states a price; the quote comes from code.
- When the call fails, the suggestion is stored as unavailable and the owner replies from the template. The booking itself never depends on the AI.
- Nothing applies a suggestion: the booking's `flags` only ever come from the rules, and the draft is shown, with a copy button, never sent.
- It runs after the response, so a customer never waits on the model.

**6. Inbox endpoint.** `GET /v1/businesses/{id}/inbox` (owner only) lists `requested` bookings, soonest pickup first (a ride tomorrow needs an answer before one next month), each with its flags, quote, the `confirmation` exactly as approval sends it, and the AI suggestion when there is one.

**7. Screen.** An Inbox tab in the dashboard. Each request is a card: customer, pickup time, flags with reasons, the quote total, the confirmation text the customer would get, and the AI suggestion in a clearly labelled "Suggestion" box (draft reply with a copy button, suggested flags). Actions: Approve, Edit (an inline form of the request's fields, then "Save and approve"), Decline (asks to confirm). A 409 or 422 is shown on the card, and a handled request leaves the list. Mobile first at 375px, tokens only, 44px touch targets, live region for results.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/config/schema.py`, `verticals/car_service.yaml` | `agent.unusual` rules |
| `backend/ridedesk/models/booking.py`, `migrations/versions/s8_add_booking_review.py` | `ai_suggestion` and `calendar_event_id` columns |
| `backend/ridedesk/assessment.py` | `assess_request`: validate, price, window and flags, shared by create and edit |
| `backend/ridedesk/inbox.py` | Status rules, approve, decline, the once-only check, the confirmation preview |
| `backend/ridedesk/suggestions.py` | Unusual rules, prompts, draft reply and flag suggestions |
| `backend/ridedesk/api/v1/inbox.py` | Inbox, approve and decline endpoints |
| `backend/ridedesk/api/v1/bookings.py` | Uses `assess_request`, schedules the suggestion task |
| `backend/tests/test_inbox_api.py`, `test_approval_gate.py`, `test_suggestions.py` | Tests |
| `frontend/src/app/inbox/` | Inbox screen, request card, API client, tests |
| `frontend/e2e/inbox.spec.ts` | Approve and decline through the real backend at 375px |
| `README.md` | Inbox endpoints and the approval gate |

## Tasks

1. `agent.unusual` in the schema and `car_service.yaml`. Verify: `pytest tests/test_config_schema.py tests/test_config_loader.py`.
2. Migration `s8_review` and the two columns. Verify: `test_models_match_migrations`, and the migration downgrades.
3. Move the shared steps of `create_booking` into `assess_request`, with the booking tests still green. Verify: `pytest tests/test_bookings_api.py`.
4. Approve, edit-then-approve and decline with the status rules, timestamps and calendar hold, test first. Verify: `pytest tests/test_inbox_api.py`.
5. The gate test (S-8.AC-4). Verify: `pytest tests/test_approval_gate.py`, and it fails when decline also sends.
6. Inbox endpoint with the confirmation preview and the 401 and 404 checks. Verify: `pytest tests/test_inbox_api.py`.
7. AI suggestions against the mock LLM: unusual rules, prompt fencing, unknown flags dropped, failure stored as unavailable, nothing applied. Verify: `pytest tests/test_suggestions.py`.
8. Inbox screen with unit tests. Verify: `npm run lint`, `npm test`, `npm run build`.
9. Playwright approve and decline at 375px, screenshots, README. Verify: `npm run e2e`, `tmp/s8-*.png`.

## Verify

- Locally: ruff, ruff format, mypy strict, pytest, and the frontend lint, format, unit tests, build and Playwright all green.
- 375px screenshots of the inbox, the edit form and a suggestion (`tmp/s8-*.png`).
