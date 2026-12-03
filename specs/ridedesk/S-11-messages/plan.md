# S-11 plan: Confirmations, notifications and templates

## Status

**State:** backend core done, rebased onto the real adapters branch; wiring waits for S-6, S-7 and S-8
**Updated:** 2026-12-03
**Now:** PR #6 is open, stacked on `feat/real-adapters` (which sits on S-5, PR #5): https://github.com/MalTarDesigns/ridedesk/pull/6
**Done:** Tasks 1 to 7. Verify green: ruff, ruff format, mypy strict, pytest 432 passed and 10 skipped on top of the final real adapters branch (`e518ee4`), after the review changes (the S-11 skips are the live Resend contract run, which needs a key, and the two `disabled` senders, which send nothing by design; the rest are other providers' live runs). Frontend lint, format, 47 unit tests and build green. Migration `s11_messages` downgrades to `real_adapters_ride_ends_at` and upgrades again (`tmp/s11-migration.txt`).
**Next:** The list under "Left for after S-6, S-7 and S-8".
**Blockers:** S-8 (approval inbox), S-6 (phone booking form) and S-7 (drivers) are not in this branch's base.
**Notes:** The Alembic revision id is `s11_messages`, chained after the real adapters revision `real_adapters_ride_ends_at`. When another branch lands between them it is re-pointed after whichever revision is then the head.

Decided now, built later:
- The production guard refuses mock email and SMS (S-18 covers the other mocks), but accepts `disabled`. With no real SMS adapter yet, production runs with `RIDEDESK_SMS_PROVIDER=disabled`. A send through a disabled channel raises `MessageError` before anything is stored, the same rule as a missing recipient, so the owner is told; the dashboard can hide that channel later (for example the SMS choice on the driver toggle).
- `booking_number` is the first 8 hex characters of the booking id, upper case. A per-business sequential number can replace it without touching templates.
- `payment_instructions` lists the enabled payment methods with their handles. S-12 adds the booking number as the payment reference and the deposit amount.
- Messages are sent synchronously inside the request, like the other adapters (S-2). A queue with retries is a later story if send volume needs it.
- Sending is not de-duplicated: each call sends and stores one message. Approval sends once because it is a one-way change from `requested` to `confirmed`, and a resend button would be an explicit second call.
- The send functions never commit the caller's session. Each message row is written in its own short-lived session on the same database, so the record of what went out survives the caller's rollback and the caller's pending changes stay theirs to commit. The booking row must already be committed, because the message refers to it (S-6 commits a new phone booking before sending).
- The production guard only acts when `RIDEDESK_ENV=production` is set, and the default is `development`, so an unset variable fails open. The production Dockerfile (S-18 branch) must set `ENV RIDEDESK_ENV=production`.

## Left for after S-6, S-7 and S-8

These need code that is not in this branch's base. Each is a call into what this branch builds.

- **Approval sends the confirmation (S-8, S-11.AC-1):** the approve action calls `send_booking_confirmation(session, adapters, config, booking)` after it saves the booking as `confirmed`. Test: approving a request leaves one `sent` confirmation in the mock outbox and in `messages`.
- **Phone booking sends the confirmation when chosen (S-6):** the phone booking form gets a "send confirmation" choice, and saving with it on makes the same call.
- **The per-booking driver toggle (S-7, S-11.AC-3):** a `notify_driver` column on `bookings` (or an owner action) and a channel choice. When it is on and a driver is assigned, the owner action builds a `DriverContact` from the `drivers` row and calls `send_driver_details(session, adapters, config, booking, driver, channel)`.
- **Done after the rebase onto S-5:** the owner-only `GET /v1/businesses/{id}/bookings/{booking_id}/messages` (task 7).
- **The dashboard view (S-8 or S-9 frontend, S-11.AC-4):** the booking detail screen lists what went out, when, to whom, and any error.

## Approach

**1. Template renderer.** `ridedesk/templates.py` holds the rendering rules, with no imports from the rest of the app:

- Templates use `{name}` placeholders, the syntax the vertical files already use. A placeholder must be a plain name: `{a.b}`, `{a[0]}`, `{a!r}` and `{a:>10}` are refused, so a template cannot reach into Python objects.
- `placeholders(text)` lists the names in a text, or raises `TemplateError` for a malformed one (an unclosed `{`, an empty `{}`).
- `render_text(text, variables)` fills them in. A name with no value raises `TemplateError` listing every missing name. It never prints a blank or the raw `{name}`.
- `STANDARD_VARIABLES` names what every booking supplies besides its form fields: `business_name`, `business_phone`, `business_email`, `booking_number`, `pickup_at` (formatted in the business timezone), `pickup_time`, `vehicle_label`, `quote_total`, `payment_instructions`.

**2. Templates are checked when the config is.** The config schema's cross-section rules gain one: every placeholder in `templates.<type>.subject` and `.body` must be a form field key or a standard variable. A typo in a template now fails when the vertical loads or an override is saved, with the field path, long before a message is sent. The render-time check is the second line of defence.

`car_service.yaml` uses the form field keys directly, so `{customer_name}` becomes `{name}` and `{customer_phone}` becomes `{phone}`.

**3. Booking variables.** `ridedesk/messages.py` builds the variables for a booking: every configured form field (an optional field the customer left out is empty), then the standard variables. Money is the quote total with its currency, or "to be confirmed" when the booking has no quote. The customer's address and number are read from the form fields `email` and `phone`, fixed keys in the same way as the pricing keys from S-3.

**4. `messages` table.** Migration `s11_messages` creates it:

| Column | Holds |
|---|---|
| `id`, `business_id`, `booking_id` | Keys. `business_id` is the tenant; both foreign keys cascade on delete |
| `channel` | `email` or `sms` (check constraint) |
| `recipient`, `recipient_kind` | The address or number, and `customer` or `driver` (check constraint) |
| `type` | The template key, for example `confirmation` |
| `subject`, `body` | What was sent. SMS has no subject; its body is the subject and body joined |
| `status` | `sent` or `failed` (check constraint) |
| `provider_message_id`, `sent_at`, `error` | The provider's id and the time on success, the reason on failure |
| `created_at`, `updated_at` | From the mixin |

One composite index on `(booking_id, business_id)` serves "what went out for this booking", and with `booking_id` leading, the cascade from a deleted booking uses it too.

**5. Send service.** In `ridedesk/messages.py`:

- `send_booking_confirmation(session, adapters, config, booking)` emails the customer the `confirmation` template.
- `send_driver_details(session, adapters, config, booking, driver, channel)` sends the `driver_assignment` template to a `DriverContact` (name, phone, email) by SMS or email. It takes a plain contact so it does not need the S-7 `drivers` table.
- Both render, send through the adapter, store one `messages` row with the outcome in a session of their own, and return it. They never commit the caller's session. A render error or a provider error is stored as `failed` with the reason and logged, never raised, because the booking change that triggered the send has already happened. A missing recipient (no email on the booking, a driver with no phone) raises `MessageError` before anything is stored, so the caller can tell the owner. So does a recipient longer than 254 characters, or a channel set to `disabled`.

**6. Real email provider and the production guard.**

- `ResendEmail` in `ridedesk/adapters/messages.py` posts to Resend's `POST https://api.resend.com/emails` with plain `httpx` (bearer key, JSON `from`, `to`, `subject`, `text`, `reply_to`; the response holds the `id`). Resend has a single small HTTP endpoint and safe test inboxes (`delivered@resend.dev`), so no SDK is needed.
- `RIDEDESK_EMAIL_PROVIDER=resend` selects it, with `RIDEDESK_RESEND_API_KEY` and `RIDEDESK_EMAIL_FROM`. Without the key or the sender it raises `ProviderNotConfiguredError`, so the shared email contract tests skip it. With both set, they send to Resend's test inbox.
- `RIDEDESK_ENV` (`development` by default). With `production`, settings refuse a `mock` email or SMS provider at startup, naming the setting.
- `RIDEDESK_EMAIL_PROVIDER` and `RIDEDESK_SMS_PROVIDER` also accept `disabled`, which production allows. Its sender refuses every send, the send service raises `MessageError` before storing, and the contract tests skip it.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/templates.py` | Placeholder parsing, rendering, standard variable names |
| `backend/ridedesk/messages.py` | Booking variables and the send service |
| `backend/ridedesk/models/message.py`, `migrations/versions/s11_create_messages.py` | `messages` table |
| `backend/ridedesk/config/schema.py`, `verticals/car_service.yaml` | Template placeholder rule, renamed variables |
| `backend/ridedesk/api/v1/messages.py` | Owner-only list of a booking's messages |
| `backend/ridedesk/adapters/messages.py`, `adapters/registry.py`, `settings.py` | `ResendEmail`, registry entry, settings and the production guard |
| `backend/tests/test_templates.py`, `test_messages.py`, `test_settings.py`, `test_messages_api.py`, `contracts/test_messages_contract.py` | Tests |
| `.env.example`, `README.md` | New settings, a Messages section |

## Changes from review

Review of PR #6 (0 high, 4 medium and smaller items), all fixed test first:

- Recipient length: an `email` form field is capped at 254 characters (`test_an_email_longer_than_an_address_can_be_is_rejected`), and both send functions raise `MessageError` before sending to a longer recipient (`test_a_customer_email_too_long_to_send_is_refused`, `test_a_driver_contact_too_long_to_send_is_refused`).
- Commit ownership: the send functions no longer commit the caller's session. The message row goes through its own short-lived session on the same bind. Tests: `test_a_send_does_not_commit_the_callers_pending_changes`, `test_the_record_of_a_send_survives_the_callers_rollback`.
- The production guard fails open when `RIDEDESK_ENV` is unset. The default stays `development` here; the production Dockerfile on the S-18 branch must set `ENV RIDEDESK_ENV=production` (recorded under "Decided now").
- Test isolation: every test builds its settings through `tests.factories.suite_settings`, which reads no `.env`, pins `env="development"` and pins maps, email, SMS, payments and the LLM to `mock`. Constructor arguments beat environment variables, so real keys in a developer's shell cannot make a test send. Test: `test_suite_settings_ignore_the_developers_environment`. The live contract runs stay opt-in through a real key in the environment, and the email one sends only to Resend's test inbox.
- Resend: each email carries its message id as the `Idempotency-Key` (the id is set before sending), and a 2xx reply whose body cannot be read is stored as `sent` with no provider id instead of `failed`. Tests: `test_the_idempotency_key_is_sent_when_given`, `test_an_accepted_email_with_an_unreadable_body_counts_as_sent`, `test_an_email_carries_its_message_id_as_the_idempotency_key`, `test_a_send_the_provider_accepted_without_an_id_is_stored_as_sent`.
- Subjects: every run of whitespace in a rendered subject, CR and LF included, collapses to one space, so customer text cannot add an email header. Test: `test_a_rendered_subject_is_one_line`.
- Index: the composite index is now `(booking_id, business_id)`, so the cascade from a deleted booking uses it. The unmerged migration was edited in place. Test: `test_messages_have_one_index_for_a_booking`.
- After the rebase onto the final real adapters branch, `ResendEmail` gained `close()`, so `Adapters.close()` releases its HTTP client like the Google maps client. Test: `test_closing_resend_closes_its_http_client`.
- Form field keys may not reuse a standard template variable's name, except `pickup_at` (`FORM_FIELDS_SHADOWED`), whose formatted value is wanted. Tests: `test_a_form_field_may_not_take_a_standard_template_variables_name`, `test_pickup_at_is_both_a_form_field_and_a_standard_variable`.

## Tasks

1. Renderer, test first: placeholders, refused forms, missing names. Verify: `pytest tests/test_templates.py`.
2. Schema rule for template placeholders and the `car_service.yaml` renames. Verify: `pytest tests/test_config_schema.py tests/test_config_loader.py`.
3. `Message` model and migration `s11_messages`. Verify: `test_models_match_migrations`, `test_every_model_table_carries_business_id`, and a downgrade to the previous head and back.
4. Booking variables and the send service, with a test that renders every message type in `car_service.yaml` for a real booking, and tests for sent, failed (provider error) and refused (no recipient) sends. Verify: `pytest tests/test_messages.py`.
5. Resend adapter, settings and the production guard. Verify: the email contract tests pass for `mock` and skip `resend` without a key; the Resend request shape is tested against a fake transport; `pytest tests/test_settings.py`.
6. README and `.env.example`. Verify: ruff, ruff format, mypy strict and pytest all green.
7. After the rebase onto S-5, the owner-only messages endpoint: 401 without a session, 404 for another business's booking (under either business id) and for an unknown booking, rows newest first. Verify: `pytest tests/test_messages_api.py tests/test_dashboard_api.py`.

## Verify

- Locally: ruff, ruff format, mypy strict and pytest all green.
- Migration `s11_messages` downgrades to `real_adapters_ride_ends_at` and upgrades again (`tmp/s11-migration.txt`).
- No test needs a key: Resend is exercised through an `httpx.MockTransport`, and the live contract run skips without `RIDEDESK_RESEND_API_KEY`.
