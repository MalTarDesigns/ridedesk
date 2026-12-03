# S-6 plan: Manual booking form and quick-add

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** PR #7 open against `feat/s-11-messages` (final S-11, `e006f6b`), review changes in: https://github.com/MalTarDesigns/ridedesk/pull/7
**Done:** Tasks 1 to 10. Backend 471 passed and 10 skipped (contract tests without keys), frontend 87 unit tests, Playwright 4 tests (3 new: manual entry, AI failure, quick-add; plus the S-5 one), all green locally. Screenshots in `tmp/s6-*.png`.
**Next:** CI green on the PR, then merge in stack order.
**Blockers:** None.
**Notes:** Rebase changes: `s6_phone_bookings` now revises `s11_messages` (one head). Phone bookings hold the calendar through `hold_window(booking, window)`, with the window the calendar check used. The booking is committed before the confirmation is sent, since the send functions write the message row in their own session. Confirmed bookings hold the calendar (`database` provider), so the calendar check and the insert in `create_booking` run under `SELECT ... FOR UPDATE` on the business row. The AI failure Playwright test now goes through S-4's real fallback (the mock LLM has nothing queued, so `/intake/parse` answers 200 with `fallback: true`), and checks it. Playwright books each confirmed ride on a random far-off day, so reruns on one database do not clash on the calendar.

Review changes (PR #7, first review):
- Maps cost: Google routes are cached in process (`CachedMaps`, 512 entries, one hour, keyed by trimmed, lower-case origin and destination; failures are not cached), and the form asks for a new preview when the owner leaves an address field, not at every pause in his typing.
- New test: with the `database` calendar, a phone booking then an overlapping one gives 201 then 409, and the preview says `available: false`.
- An unexpected error from the confirmation send, after the commit, is rolled back and logged with the booking id and error type only (no exception text, which may hold customer details), and the response says `sent: false` with a fixed line. A provider failure also shows a fixed line; its own words stay in the message row and the logs.
- The preview's `problem` is shown under "It needs" (it carries the maps reason, such as no driving route).
- Every booking response carries the business `currency`; the detail screen uses it for the owner's price instead of a USD fallback.
- Copy: "Your price will be charged."
- Mic button: one label, "Dictate", with `aria-pressed`; a shown error when listening cannot start; on close its handlers are cleared and it is aborted. On Android Chrome it listens one phrase at a time (`continuous = false`), because continuous mode there repeats earlier final phrases.
- The "Booked." line sits in a live region that is on screen, empty, before the booking loads, so screen readers announce it.
- The business-row lock is taken only for bookings whose status holds the calendar (phone bookings), so online requests never queue.
- Comments no longer say S-11 sends the confirmation: it is sent here, right after the save.
- The manual entry Playwright test is named for what it checks: no parser call at all.

Decided now, built later:
- Any later send of a confirmation (approval in S-8, a resend) must first check for an existing `confirmation` message row on the booking, so a phone booking that already confirmed is not confirmed twice.
- Field labels for the owner: the form shows the configured labels, which are written for customers ("Your name"). Owner-facing labels, if wanted, come with Settings (S-9).

## Approach

**1. Backend: what the form needs, owner only.**

| Endpoint | Does |
|---|---|
| `GET /v1/businesses/{id}/booking-form` | The business's form fields (key, label, type, required, options) and currency, so the dashboard draws the form from config, not code |
| `POST /v1/businesses/{id}/bookings/preview` | Takes the same trip details as `/quotes` and answers with the quote (or what is missing to price it) and whether the calendar is free. Saves nothing |

Both depend on `OwnedBusinessIdDep`: 401 without a session, 404 for another business. The preview reuses `quote_trip` and the same `ride_window` and `is_available` the booking endpoint uses, so what the owner sees is what saving checks.

**2. Backend: phone bookings.** `BookingCreate` gains two optional, owner-only fields. Sending either on an online request is a 422, so a customer can never set a price.

- A phone booking is saved as `confirmed` with `approved_at` set, because the owner entering it is the approval. Online requests stay `requested`.
- `price`: the owner's price (`Decimal`, more than 0, two places). It is stored as `owner_price` next to the calculated `quote_total`, which is kept, so the difference can always be reported. The difference is also written to the application log (booking id, quote, price, difference). `BookingOut` gains `owner_price`.
- `send_confirmation`: stored on the booking (default false). S-11 sends the message for bookings that ask for it.
- Migration `s6_phone_bookings` adds `owner_price` (nullable numeric) and `send_confirmation` (boolean, default false).

**2b. Phone booking confirmation (after the rebase onto S-11).** When `send_confirmation` is set, `create_booking` calls `send_booking_confirmation` after the commit, so a failed send can never lose the booking. The create response (`BookingCreated`) adds `confirmation`: null when not asked, else `sent` and the `problem` (a `MessageError` such as no customer email or email turned off, or the provider error S-11 stored as `failed`). The confirmation's total is the owner's price when he set one. The dashboard shows "Booked. Confirmation sent." or "Booked, but the confirmation was not sent: <reason>." at the top of the new booking.

**3. Frontend: the booking form** (`/bookings/new`).

- Loads the form config, then builds a typed reactive form from it: one control per field, with `required`, email and number validators by type. Text, phone, email and address are inputs, a textarea is a textarea, a number is a number input, a datetime is `datetime-local`, and a select is `mat-select`.
- As trip fields change (debounced, latest wins), it asks for the preview and shows the itemised quote and "Free at that time" or "Busy at that time".
- "Your price (optional)" shows the difference from the quote as it is typed.
- "Send the customer a confirmation" checkbox, on by default.
- Book posts a phone booking and opens the new booking's detail screen. A 422 puts each message on its field, a 409 says the time is taken.

**4. Frontend: quick-add on the dashboard home.** A text box above the bookings list, with "Fill in the form" and "Enter by hand".

- The note is handed to the form through a small in-memory service, not the URL, so customer details stay out of browser history.
- The form sends the note to `POST /v1/businesses/{id}/intake/parse` and pre-fills what comes back. Fields in `unclear` or below 0.6 confidence get a warning outline and "Check this", required fields in `missing` get "Not in the note", and a summary says how many were filled and how many to check.
- When parsing fails (`fallback: true`, an HTTP error, or the endpoint missing), the form still opens, says the note could not be read, and puts the note in the textarea field (`notes` in the car service form) so nothing typed is lost. The owner books by hand.

**5. Mic button.** Uses the Web Speech API (`SpeechRecognition`, or `webkitSpeechRecognition` in Chrome and Safari) behind an injection token, so unit tests pass a stub. Where neither exists the button is not rendered. It toggles listening, appends the final transcript to the box, and announces "Listening" through `aria-pressed` and a live region.

**6. Tests.** Backend: pytest for both new endpoints (auth, tenancy, shapes) and for phone bookings (confirmed, price stored and logged, owner fields refused on online requests, the confirmation choice stored). Frontend: Vitest with `HttpTestingController` for the form, the pre-fill and highlighting, the fallback, the price difference, submit errors, quick-add and the mic button with a stub. Playwright at 375px: manual entry with the mock LLM (no AI), AI failure (the mock LLM falls back, or the endpoint is missing before the rebase), and quick-add with the parse response stubbed by Playwright's network routing, since the backend's mock LLM cannot be scripted from a browser.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/api/v1/bookings.py` | Form config, preview, phone booking changes |
| `backend/ridedesk/models/booking.py`, `migrations/versions/s6_add_owner_price_and_confirmation.py` | New columns |
| `backend/tests/test_booking_form_api.py`, `test_dashboard_api.py` | Tests |
| `frontend/src/app/booking-form/` | Form page, quick-add, mic button, API client, types |
| `frontend/src/app/bookings/` | `create` on `BookingsApi`, quick-add on the list, owner price on the detail |
| `frontend/e2e/booking-form.spec.ts` | Playwright |
| `README.md` | New endpoints and the booking form |

## Tasks

1. Form config and preview endpoints, test first. Verify: `pytest tests/test_booking_form_api.py`.
2. Phone bookings confirmed, owner price and confirmation choice, migration, test first. Verify: `pytest`, `test_models_match_migrations`.
3. Frontend types and API client. Verify: `npm test`.
4. Booking form page with quote, availability, price override and submit. Verify: `npm test`.
5. Quick-add, pre-fill with highlighting, and the fallback. Verify: `npm test`.
6. Mic button with a stubbed recognizer. Verify: `npm test`.
7. Playwright for manual entry, AI failure and quick-add, with 375px screenshots. Verify: `npm run e2e`, `tmp/s6-*.png`.
8. README, backlog, plan status. Verify: all checks green.
9. Rebase onto S-11: one migration head, `ride_ends_at`, the confirmation send with its outcome in the response, and Playwright through the real fallback. Verify: pytest (both send outcomes), `npm test`, Playwright, CI.
10. Review changes (listed under Status). Verify: pytest, `npm test`, Playwright, CI.

## Verify

- Locally: ruff, ruff format, mypy strict, pytest, and the frontend lint, format check, unit tests, build and Playwright all green.
- 375px screenshots of the quick-add box, the pre-filled form and the fallback (`tmp/s6-*.png`).
