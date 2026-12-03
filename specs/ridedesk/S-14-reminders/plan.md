# S-14 plan: Day-before reminders

## Status

**State:** done, PR open against `feat/s-13-stripe`
**Updated:** 2026-12-03
**Now:** Branch `feat/s-14-reminders`, rebased onto the final S-13 (`feat/s-13-stripe` d20f298, PR #13), pushed, PR #15 (https://github.com/MalTarDesigns/ridedesk/pull/15) opened against it.
**Done:** Tasks 1 to 6, then the rebases. Verify green on a fresh database: ruff, ruff format, mypy strict, pytest 934 passed and 15 skipped (live providers without keys, and the `disabled` senders). Frontend lint, format, 202 dashboard and 29 widget unit tests, build and all 16 Playwright tests, the reminders spec included, on a fresh database. Migration `s14_reminders` downgrades to `s13_payment_links` and upgrades again, one head (`tmp/s14-migration.txt`). Screenshots at 375px: `tmp/s14-inbox-reminders.png`, `tmp/s14-inbox-reminders-done.png`.
**Next:** The owner merges in order. Review changes are below.
**Blockers:** none.
**Notes:** The Alembic revision id is `s14_reminders`, chained after `s13_payment_links`.

Review changes (PR #15):
- The booking's message list shows the four statuses: "Waiting for approval" (neutral) for `pending`, "Skipped" for `skipped`, and it is titled "Messages".
- Each payment link row records the message that carried it (`payment_links.message_id`, added by `s14_reminders`), so one message's links can be turned off alone.
- The job locks each ride and reads it again (status, pickup, no reminder yet) before writing its reminder. Auto-send locks the reminder and checks it again before sending, which also closes the race between an owner's skip and the job's send.
- Links from text that is never sent (a losing run, a render failure) are stored on their own commit, then turned off one by one; a provider failure is logged with the link reference and the error type only, never fails the job, and leaves the row active for `deactivate_links` to retry.
- The job first retires pending reminders whose ride was cancelled or has started: stored `skipped` with the reason "the ride is no longer coming up", links turned off. Skip also turns off the reminder's links.
- Approval renders the reminder again, with the same message id as the idempotency key, so the customer gets the current wording and payment lines; the old text's links are turned off.
- A template that fails to render counts as not sendable and stores nothing, so a fixed template is picked up by the next run.
- `reminders.hours_before` is at most 168 (a week), which bounds the job's first scan.
- The job endpoint checks for the header before revealing 503, and production needs a job secret of at least 32 characters.
- The queue moves focus to the next card, or the heading, after a card leaves; tracks busy cards separately; drops a card on a 409 that says it was already sent or skipped; and speaks of upcoming rides rather than tomorrow.
- Tests: concurrent runs with a link template (one live link per ride), the losing-race path with and without a provider failure, a ride cancelled while the job waits for its lock, auto-send re-checks, retirement, a real two-thread approval (one 200, one 409, one email), approval after pickup, re-rendering on approval, skip turning off links, the render-failure retry, and the jobs endpoint test running at a fixed far-future time.

Changed at the rebase:
- The S-11 send function in its final form (its own session for the message row, the message id as the email idempotency key, the recipient length check, one-line subjects) is split into `compose` and `deliver`. Confirmations and driver messages behave exactly as before. A reminder is composed and claimed in the job's own session, so the idempotency key is the reminder's id whether it is sent by the job or on approval.
- `compose` renders through S-13's `LinkLog` and returns the message with the payment link rows its text carries; the send function and the job save them together. A job run that loses the race for a ride switches off any link it made, since that text is never sent.
- Rendering passes the payments provider, so a reminder template that uses `{payment_instructions}` gets a payment link like a confirmation; the car_service reminder does not use it, so the job creates no links (`test_a_reminder_makes_a_payment_link_only_when_its_template_asks_for_one`). The link is made when the reminder is written, which with approval on is before the owner sends it.
- The reminders screen is a section of the S-8 inbox ("Reminders to approve"), below the requests. The separate `/reminders` route and tab are gone.
- `RIDEDESK_JOB_SECRET` is its own production validator beside the S-11 mock-provider rule and the S-13 live-key rule; a test checks the three together.

Decided now, built later:
- A pending reminder's text is fixed when it is written. Nothing changes a confirmed ride's pickup today; if a later story adds that, it should delete the ride's pending reminder so the next run writes a fresh one.
- Reminders go by email only, to the booking's `email` field. With a real SMS provider (none yet, see S-11) a reminder by SMS is a second template send, not a schema change.
- A reminder whose send failed is not retried by the job, because a ride never gets two reminders. The owner sees the failure in the booking's messages (S-11) and can call the customer.
- `agent.actions_needing_approval` lists `send_reminder`, but the switch S-14 reads is `reminders.auto_send`, the setting S-2 defined for exactly this. The agent list governs what the AI may do (S-16); reminders are not sent by the AI.
- Cloud Scheduler setup (the job, its schedule and the header) is S-18. This story gives it the endpoint and the env var.

## Approach

**1. Pending reminders live in `messages`.** A reminder is a message that has not gone out yet, so it stays in the table that already records every customer message, instead of a second table that would copy recipient, subject and body. Migration `s14_reminders`:

- `messages.status` gains two values: `pending` (written, waiting for the owner) and `skipped` (the owner chose not to send it). `sent` and `failed` keep their meaning.
- A partial unique index, `uq_messages_one_reminder_per_booking` on `(booking_id) WHERE type = 'reminder'`, makes a second reminder for the same ride impossible in the database, whatever runs the job and however often.

The text is rendered when the reminder is written, so the owner approves exactly what the customer will read.

**2. The job.** `ridedesk/reminders.py`, `create_due_reminders(session, adapters, verticals_dir, now)`:

- Finds bookings in a calendar-holding status (`HOLDS_CALENDAR`) with pickup still ahead and no reminder yet, groups them by business, and loads each business's merged config.
- The window is `now < pickup_at <= now + reminders.hours_before`. Times are stored in UTC, so the window is exact in any timezone; the business timezone is used where it matters to the customer, in the rendered pickup time.
- A business whose config has no `reminder` template is skipped (a vertical may not send reminders), as is a booking with no customer email or a deployment with email `disabled`. Neither writes a row, so a fix (an email added, a provider turned on) is picked up by the next run.
- Each reminder is claimed before anything is sent: the `pending` row is inserted in a savepoint and committed. A concurrent run that tries the same booking hits the unique index, rolls back its savepoint and moves on, so only the run that wrote the row can send it.
- With `reminders.auto_send` on, the claimed reminder is sent at once and stored `sent` or `failed`. Off (the default), it stays `pending` for the owner.
- One business's broken config is logged and skipped, not allowed to stop every other business's reminders.
- It returns counts (`created`, `sent`, `awaiting_approval`, `not_sendable`) for the scheduler log. No customer data is logged.

The send service from S-11 is split into compose (render and build the row) and deliver (send a built row and record the outcome), so a reminder approved later goes through the same code as one sent at once.

**3. The job endpoint.** `POST /v1/jobs/reminders`, for Cloud Scheduler:

- Guarded by `X-RideDesk-Job-Secret`, compared with the `RIDEDESK_JOB_SECRET` setting by `hmac.compare_digest`. No header is 401, a wrong one is 403. With no secret configured the endpoint is 503, never open.
- The secret is a `SecretStr`, so it does not appear in settings reprs or logs. Production refuses to start without it.
- It runs the job with the current time and returns the counts.

**4. Owner endpoints**, owner session only, 404 for another business's ids:

- `GET /v1/businesses/{id}/reminders`: pending reminders for rides that still hold the calendar and have not started, soonest pickup first, each with its pickup time, recipient, subject and body.
- `POST /v1/businesses/{id}/reminders/{message_id}/approve`: sends it and returns the stored message (`sent`, or `failed` with the reason). The row is locked (`SELECT ... FOR UPDATE`), so two taps send once.
- `POST /v1/businesses/{id}/reminders/{message_id}/skip`: marks it `skipped`.
- Both answer 409 when the reminder is no longer pending, or its ride was cancelled or has started.

**5. Frontend.** A `ReminderQueue` component, shown as the "Reminders to approve" section of the inbox: a list of cards (pickup time, recipient, the message) with Send and Skip buttons, mobile first at 375px, 44px touch targets, all styling from the tokens. A sent or skipped reminder leaves the list; an error is shown on its card.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/models/message.py`, `migrations/versions/s14_reminders.py` | New statuses, one-reminder index |
| `backend/ridedesk/messages.py` | Compose and deliver split, `REMINDER` key |
| `backend/ridedesk/reminders.py` | The job, approve and skip |
| `backend/ridedesk/api/v1/jobs.py`, `api/v1/reminders.py` | Job endpoint, owner endpoints |
| `backend/ridedesk/settings.py`, `.env.example` | `RIDEDESK_JOB_SECRET` and its production rule |
| `backend/verticals/car_service.yaml` | Reminder text names the day, not "tomorrow" |
| `backend/tests/test_reminders.py`, `test_reminders_api.py`, `test_jobs_api.py` | Tests |
| `frontend/src/app/reminders/*`, `inbox/inbox-page.*`, `e2e/reminders.spec.ts` | Reminders section of the inbox, Playwright test |
| `README.md` | A Reminders section |

## Tasks

1. Model statuses, index and migration `s14_reminders`. Verify: `test_models_match_migrations`, a downgrade to `s13_payment_links` and back.
2. Compose and deliver split, with the S-11 tests unchanged. Verify: `pytest tests/test_messages.py tests/test_messages_api.py`.
3. The job, test first: inside and outside the window, statuses that do not hold the calendar, approval by default, auto-send, no email, a business without a reminder template, run twice, run concurrently. Verify: `pytest tests/test_reminders.py`.
4. Job endpoint and setting: 401, 403, 503, 200 with counts, the secret absent from logs, production refuses a missing secret. Verify: `pytest tests/test_jobs_api.py tests/test_settings.py`.
5. Owner endpoints: list, approve, skip, 401, 404 across tenants, 409 when not pending or the ride is cancelled. Verify: `pytest tests/test_reminders_api.py`.
6. Reminders section with unit tests, a Playwright test and 375px screenshots. Verify: frontend lint, format, unit tests, build and `npm run e2e`; `tmp/s14-inbox-reminders.png`.

## Verify

- Backend: ruff, ruff format, mypy strict and pytest all green.
- Migration `s14_reminders` downgrades to `s13_payment_links` and upgrades again (`tmp/s14-migration.txt`).
- Frontend: lint, format, unit tests and build green.
