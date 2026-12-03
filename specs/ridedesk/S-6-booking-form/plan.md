# S-6 plan: Manual booking form and quick-add

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** Built and green on `feat/s-6-booking-form` (from S-5 at `77f82ce`), pushed, no PR yet. Waiting for the coordinator's rebase onto the final base.
**Done:** Tasks 1 to 8. Backend 249 tests, frontend 68 unit tests, Playwright 4 tests (3 new: manual entry, AI failure, quick-add; plus the S-5 one), all green locally. Screenshots in `tmp/s6-*.png`.
**Next:** Rebase onto the base named by the coordinator: re-point `s6_phone_bookings` after the new head, and, with `feat/real-adapters`, set `bookings.ride_ends_at` from `_window()` in `create_booking`. Re-run Playwright; the AI failure test then goes through S-4's real fallback instead of a 404. Then open the PR.
**Blockers:** None. S-4's parse endpoint is not on this base yet; the frontend is built against its contract (`IntakeParse` in `backend/ridedesk/intake.py` on `feat/s-4-intake-parser`) with mocked HTTP, and works whether the endpoint answers or not.
**Notes:** Runs in parallel with S-7 to S-10. The calendar check and the insert in `create_booking` run under `SELECT ... FOR UPDATE` on the business row, so once confirmed bookings hold the calendar (`feat/real-adapters`), two saves for one slot cannot both pass the check. The migration id is `s6_phone_bookings`, re-pointed into one line when the stack is rebased.

Decided now, built later:
- Sending the confirmation: S-11. This story stores the owner's choice on the booking (`send_confirmation`), which is S-11's hook ("on phone booking, when chosen in S-6").
- Field labels for the owner: the form shows the configured labels, which are written for customers ("Your name"). Owner-facing labels, if wanted, come with Settings (S-9).
- Holding the calendar when a booking is saved: `feat/real-adapters` (a `database` calendar provider that treats confirmed bookings as busy). This story takes the lock that makes it safe.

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

## Verify

- Locally: ruff, ruff format, mypy strict, pytest, and the frontend lint, format check, unit tests, build and Playwright all green.
- 375px screenshots of the quick-add box, the pre-filled form and the fallback (`tmp/s6-*.png`).
