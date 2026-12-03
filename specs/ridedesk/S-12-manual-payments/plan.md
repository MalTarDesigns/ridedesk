# S-12 plan: Manual payments and payment tracking

## Status

**State:** done, waiting for the rebase
**Updated:** 2026-12-03
**Now:** Branch `feat/s-12-manual-payments` is pushed, with no PR yet. It sits on `feat/s-11-messages` (b9216fd) and is rebased once the stories in front of it land.
**Done:** Tasks 1 to 7. Verify green: ruff, ruff format, mypy strict, pytest 444 passed and 10 skipped (the skips are live provider runs that need keys). Frontend lint, format, 55 unit tests and build green. Playwright 2 passed at 375px against a seeded backend, with screenshots `tmp/s12-unpaid.png`, `s12-deposit-paid.png`, `s12-paid-in-full.png` and `s12-refunded.png`. Migration `s12_payments` downgrades to `s11_messages` and upgrades again (`tmp/s12-migration.txt`).
**Next:** At the rebase onto S-6: `booking_total()` returns `booking.owner_price` when it is set, else the quote total, with a test. Re-point `s12_payments` at the head it then follows.
**Blockers:** None.
**Notes:** The base has S-3 to S-5 and S-11 core, not S-6 to S-10. The Alembic revision is `s12_payments` after `s11_messages`, re-pointed at the rebase. Concurrent refunds are serialised with a row lock on the booking, so two at once cannot refund more than was paid.

Decided now, built later:
- The amount a booking owes is `booking_total()` in `ridedesk/payments.py`. The owner's own price (S-6's `bookings.owner_price`) wins over the quote. S-6 is not in this base, so until the rebase the function reads the quote total, and the rebase changes that one function and adds its test.
- Payment status is derived from the recorded payments every time it is read, not stored on the booking. S-15's "payments collected by method" reads the `payments` rows directly.
- Settings (S-9) edits a method's handle and whether it is on. The other method fields (display name, instructions, QR image, deposit percent, instant) are set in the vertical config or its overrides, the v1 rule that Settings shows only what the owner changes.
- `instant` is stored and returned for the screen. It changes no rule in v1.

## Approach

**1. `payments` table.** Migration `s12_payments` creates it:

| Column | Holds |
|---|---|
| `id`, `business_id`, `booking_id` | Keys. `business_id` is the tenant; both foreign keys cascade on delete |
| `kind` | `payment` or `refund` (check constraint) |
| `method` | The payment method key from the config, for example `zelle` |
| `amount` | Positive, two decimals (check constraint), in the business currency |
| `note` | Optional, what the owner typed |
| `created_at`, `updated_at` | From the mixin. `created_at` is when it was recorded |

One composite index on `(business_id, booking_id)`, the same shape as `messages`.

**2. Payment status rules.** In `ridedesk/payments.py`, from the rows and the booking total. Net paid is payments minus refunds.

| Status | When |
|---|---|
| `unpaid` | Nothing recorded, or nothing paid yet |
| `deposit_paid` | Net paid is above zero and below the total (or the total is not known yet) |
| `paid_in_full` | Net paid reaches the total |
| `refunded` | At least one refund, and net paid is back to zero |

A refund larger than the net paid is refused, so net paid never goes below zero. Amounts are `Decimal` throughout.

**3. Manual method adapters (AC-4).** `ridedesk/adapters/payments.py` gains a `ManualMethod` protocol with one method, `instructions(method, due) -> str`, where `due` carries the booking number, the total and the deposit. `StandardManualMethod` builds the line from the config alone (display name, instructions, handle, QR image link, deposit). `MANUAL_METHODS` maps a method key to a special adapter, and any key not in it uses the standard one. A new method is therefore a config entry, plus an adapter registered under its key if its instructions need special wording. Core code never names a method.

**4. Confirmation text (AC-2).** `payment_instructions` moves to `ridedesk/payments.py` and takes the booking. It lists each enabled manual method through its adapter, under one line that names the booking number as the memo reference. Nothing enabled gives an empty text. S-11's `booking_variables` calls it, so the `{payment_instructions}` placeholder is unchanged.

**5. Owner endpoints.** `ridedesk/api/v1/payments.py`, owner only, scoped by business like the messages endpoint:

- `GET /v1/businesses/{id}/bookings/{booking_id}/payments` returns the summary: status, currency, total, paid, balance, the recorded rows (newest first) and the methods the owner can pick (enabled ones first).
- `POST` the same path records one payment or refund (`amount`, `method`, optional `note`, `kind` defaulting to `payment`) and returns the new summary with 201. An unknown method, a non-positive amount, more than two decimals, or a refund above the net paid is a 422 with the field named.

**6. Mark-paid screen (AC-3).** A `BookingPayments` component on the booking detail screen, so `booking-detail` only gains one tag. It shows the status, total, paid and balance, then a form already filled in: the amount is the balance (or the total when nothing is paid), and the method is the first enabled one. With those defaults right, recording a payment is one tap on "Mark paid". The owner can change the amount, pick a method from a button group, add a note, or switch to "Refund". Built at 375px first, every control at least 44px, a live region for the result.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/payments.py` | Booking total, status rules, recording, payment instructions |
| `backend/ridedesk/adapters/payments.py` | `ManualMethod`, `StandardManualMethod`, `MANUAL_METHODS` |
| `backend/ridedesk/models/payment.py`, `migrations/versions/s12_create_payments.py` | `payments` table |
| `backend/ridedesk/messages.py` | Calls the new `payment_instructions` |
| `backend/ridedesk/api/v1/payments.py`, `api/v1/__init__.py` | Owner endpoints |
| `backend/tests/test_payments.py`, `test_payments_api.py`, `test_manual_method_plugin.py` | Tests |
| `frontend/src/app/bookings/booking-payments.*`, `payments-api.ts`, `payment.ts` | Screen, client, types |
| `frontend/e2e/mark-paid.spec.ts` | Playwright at 375px |
| `README.md` | A Payments section |

## Tasks

1. Status rules and booking total, test first, as pure functions. Verify: `pytest tests/test_payments.py`.
2. `Payment` model and migration `s12_payments`. Verify: `test_models_match_migrations`, `test_every_model_table_carries_business_id`, a downgrade to `s11_messages` and back (`tmp/s12-migration.txt`).
3. Manual method adapters and `payment_instructions` with the booking number and deposit, each method field covered. Verify: `pytest tests/test_payments.py tests/test_messages.py`.
4. The fake-method test: a test-only adapter registered under a new key plus a config override, with no core change, shows in the confirmation and is accepted by mark paid. Verify: `pytest tests/test_manual_method_plugin.py`.
5. Owner endpoints: 401 without a session, 404 across tenants, 422 cases, status moving through all four values. Verify: `pytest tests/test_payments_api.py`.
6. Frontend component, API client and unit tests; Playwright mark-paid flow with 375px screenshots. Verify: lint, format, unit tests, build, `npx playwright test e2e/mark-paid.spec.ts`.
7. README Payments section, backlog and plan status. Verify: ruff, ruff format, mypy strict and pytest all green.

## Verify

- Backend: ruff, ruff format, mypy strict and pytest all green.
- Frontend: lint, format, unit tests, build and the Playwright run, with `tmp/s12-*.png` at 375px.
- Migration `s12_payments` downgrades to `s11_messages` and upgrades again.
