# Design decisions

The decisions behind RideDesk, one section each, written to be said out loud in an interview. Each one gives the decision, what else was considered, why, what it costs, and where it lives in the code.

## 1. Code first, AI only for messy input

**Decision.** Pricing, availability, validation, flags, messages, payments and reports are plain code. A language model (Claude by default, or Gemini or an OpenAI model, see 15) does four small jobs: it reads a free-text request into booking fields, drafts a reply for an unusual online request, suggests flags, and writes an optional two or three sentence summary of the weekly report.

**Considered.** An agent that runs the whole booking conversation and calls tools for quotes and the calendar.

**Why.** The rules of a car service are known and fixed. Code gets them right every time, is cheap to run and is easy to test. The model is only used where the input is unpredictable: a text message from a customer, a note the owner dictates.

**Trade-off.** Less "magic". A customer cannot chat with the widget; they fill in a form.

**Where.** `backend/ridedesk/intake.py` (parse), `backend/ridedesk/suggestions.py` (drafts and flag suggestions), `backend/ridedesk/report_summary.py` (summary). Everything else in `backend/ridedesk/` makes no model call.

## 2. AI never sets a price, and everything works when the AI fails

**Decision.** The quote comes only from `pricing.py`. Only the owner can replace it, with their own price on a phone booking. The model never sets a price: its output can fill in form fields, and price is not one of them. Every AI call has a fallback.

**Considered.** Letting the model quote "around $150" in a drafted reply.

**Why.** A wrong price is a real cost to the business and a broken promise to the customer. A failed or slow model call must not stop a booking.

**Trade-off.** Some useful AI output is thrown away: a draft that names an amount of money is withheld, and a summary that states a number the report does not hold is dropped.

**Where.**
- `backend/ridedesk/pricing.py`: pure functions, `Decimal` money, no database and no clock.
- `backend/ridedesk/intake.py`: the prompt forbids prices, and `price` is not a form field, so it cannot reach the booking. A failure answers `fallback: true` and the owner gets the normal form.
- `backend/ridedesk/suggestions.py`: drops unknown flags and withholds a draft that names money.
- `backend/ridedesk/report_summary.py`: checks every number in the summary against the report's facts.
- Tests: `backend/tests/test_intake.py`, `test_suggestions.py`, `test_report_summary.py`.

## 3. The approval gate

**Decision.** Nothing reaches a customer for an online request until the owner approves it. For an online request, approval is the only code path that sends anything. Phone bookings skip the gate, because the owner is the one entering them.

**Considered.** Auto-confirming requests that look normal.

**Why.** The owner wants control over who rides and at what price, and AI drafts are only suggestions. One code path that sends is easy to reason about and easy to test.

**Trade-off.** The customer waits for the owner. The inbox and the response-time metric on the weekly report make that wait visible.

**Where.** `backend/ridedesk/inbox.py` (approve, decline), `backend/ridedesk/api/v1/inbox.py`. `backend/tests/test_approval_gate.py` walks a request through every other path and checks no message was stored or sent, then checks approval sends exactly one.

## 4. Config-driven verticals

**Decision.** Everything about a kind of business lives in a YAML file, `backend/verticals/<vertical>.yaml`, validated by one Pydantic schema. Each business's own changes are stored in the database and merged on top.

**Considered.** Hard-coding the car service rules, and adding a second business type later by branching in code.

**Why.** A funeral home is the likely next vertical. If the core never names a vertical, adding one is a config file, not a fork.

**Trade-off.** A schema to maintain, and the core is still ride-shaped (a vehicle, a pickup time, a distance or hours). A vertical with different pricing needs a new pricing rule in code. See "Adding a vertical" in the README.

**Where.** `backend/ridedesk/config/schema.py`, `backend/ridedesk/config/loader.py`. `backend/tests/test_core_is_vertical_free.py` reads every core module's syntax tree and fails if any of them names a vertical.

## 5. Adapters with mocks and contract tests

**Decision.** Maps, calendar, email, SMS, payments and the LLM each sit behind a small interface. Each has a mock that needs no keys. An env var picks the implementation. Every implementation passes the same contract tests.

**Considered.** Calling the vendor SDKs directly, and mocking them in each test.

**Why.** The whole app runs and every test passes with no API key, so a reviewer can clone it and run it. The contract tests are written to check that a real provider behaves like the mock the other tests rely on.

**Trade-off.** An extra layer, and a mock can drift from the real service. The live contract runs close that gap, but they run only when a key is set, and no provider keys exist for this project yet.

**Where.** `backend/ridedesk/adapters/` (interfaces, mocks, real providers), `backend/ridedesk/adapters/registry.py` (provider name to class), `backend/tests/contracts/` (one suite per interface).

## 6. Multi-tenant: `business_id` everywhere, plus a composite foreign key

**Decision.** Every table except `businesses` carries a `business_id` foreign key. Every owner query is scoped to the business. A booking's driver is referenced by `(driver_id, business_id)`, so the database itself refuses a driver from another business.

**Considered.** One database per business, or Postgres row-level security.

**Why.** One database is cheapest for a handful of small businesses. A column plus scoped queries is simple to read. The composite key moves one easy-to-miss rule from code into the database.

**Trade-off.** Every query has to remember the scope. The tests check it, and the owner routes answer 404 for another business's id so ids are not confirmed to exist.

**Where.** `TenantMixin` in `backend/ridedesk/db.py`, the composite key in `backend/ridedesk/models/booking.py` (with `UniqueConstraint("id", "business_id")` in `models/driver.py`). `backend/tests/test_tenancy.py` fails if any table is missing `business_id`.

## 7. Idempotency wherever money or messages move

**Decision.** A retry never records a payment twice or sends a message twice.

**Considered.** Trusting the client and the network not to retry.

**Why.** Phones drop connections mid-save, and Stripe retries webhooks. Without keys, a retry means a double charge record or a second email to a customer.

**Trade-off.** Extra columns and unique constraints, and code that handles "already recorded".

**Where.**
- `payments.idempotency_key`, unique per business (`backend/ridedesk/models/payment.py`). The owner's "Mark paid" sends a uuid; Stripe events use `stripe:checkout:<session id>` and `stripe:refund:<refund id>` (`backend/ridedesk/api/v1/webhooks.py`, `backend/ridedesk/payments.py`).
- Each email carries its message id as Resend's `Idempotency-Key` (`backend/ridedesk/adapters/messages.py`).
- One reminder per booking, enforced by a partial unique index (`backend/ridedesk/models/message.py`), and the reminder job locks each ride before writing (`backend/ridedesk/reminders.py`).

## 8. The calendar is the database

**Decision.** Availability comes from the bookings table: a slot is busy when a confirmed booking of the same business overlaps it. Confirming takes a row lock on the business, so two confirmations for one slot cannot both pass.

**Considered.** Google Calendar as the source of truth.

**Why.** No external account to set up, nothing lost on restart, and the lock and the check happen in the same database as the booking.

**Trade-off.** The owner cannot block time that has no booking (a day off, say). An external calendar can be added later behind the same interface.

**Where.** `backend/ridedesk/adapters/calendar.py` (`database` provider), `backend/ridedesk/availability.py` (`lock_business`, `hold_window`), `HOLDS_CALENDAR` in `backend/ridedesk/models/booking.py`. Tests: `backend/tests/test_database_calendar.py`, `test_availability.py`.

## 9. Stacked pull requests

**Decision.** Each story is its own pull request, based on the one before it, merged in order.

**Considered.** One long-lived branch, or one large pull request at the end.

**Why.** Each PR is small enough to review in one sitting, has its own acceptance criteria and proof, and CI runs on every one.

**Trade-off.** Rebasing. When an early PR changes after review, every PR above it is rebased.

**Where.** The merge order is in the Status block of `specs/ridedesk/backlog.md`, and each story's plan is in `specs/ridedesk/<story>/plan.md`.

## 10. One Stripe account in v1

**Decision.** Card payments go to one platform Stripe account, through a Payment Link per confirmation, confirmed by a signed webhook.

**Considered.** Stripe Connect, with a connected account per business.

**Why.** RideDesk serves one business today. Connect adds onboarding, fees and more webhook types for no gain yet.

**Trade-off.** Before a second business turns card payments on, it needs Stripe Connect, so its customers pay it and not the platform. This is written down in the README and `docs/deploy.md`.

**Where.** `backend/ridedesk/adapters/payments.py`, `backend/ridedesk/payments.py`, `backend/ridedesk/api/v1/webhooks.py`.

## 11. Angular Material plus design tokens, mobile first

**Decision.** The dashboard uses Angular Material (M3). Every color, spacing step, radius, font size and shadow is a `--rd-*` CSS custom property in one tokens file, and the Material theme reads its colors from the same properties. Every screen is designed at 375px first and widened with `min-width` media queries.

**Considered.** Tailwind.

**Why.** Material is the standard on Angular teams, and its components are accessible out of the box: labelled fields, focus handling, keyboard support. The owner runs the business from their phone, so the phone layout comes first.

**Trade-off.** Material's look is recognisable, and its bundle is larger than hand-written components.

**Where.** `frontend/src/styles/_tokens.scss`, the components in `frontend/src/app/`.

## 12. The widget is an Angular Element in Shadow DOM

**Decision.** The booking widget is one script and one custom element, `<ridedesk-booking-widget business-id="...">`, rendered in a shadow root. It uses plain HTML controls, not Material.

**Considered.** An iframe, or a plain JavaScript widget.

**Why.** One script tag works on almost any website. The shadow root keeps the page's CSS out of the widget and the widget's CSS out of the page. Material's select and datepicker open in an overlay outside the shadow root and would roughly double the bundle, so the widget uses native controls.

**Trade-off.** The site must allow a custom script tag, which some hosted site builders limit. The bundle is 55,005 bytes gzipped (measured on 3 December 2026).

**Where.** `frontend/projects/widget/src/app/booking-widget.ts` (`ViewEncapsulation.ShadowDom`), `frontend/projects/widget/src/main.ts`. `frontend/e2e/widget.spec.ts` loads it on a page with hostile global CSS and checks neither side changes the other.

## 13. Neon instead of Cloud SQL (awaiting the owner's approval)

**Decision.** The recommendation is Neon Postgres: the Free plan during setup, then Launch before the widget goes live. Nothing is created until the owner approves.

**Considered.** Cloud SQL `db-f1-micro`.

**Why.** RideDesk is idle most of the day. Neon scales to zero and was estimated at a floor of about $6.80 a month on Launch (more with real use), against about $9.45 for the smallest Cloud SQL instance, which bills every hour. Restoring to a point in time is a branch, not a new instance.

**Trade-off.** A second vendor and bill, a password in a connection string instead of IAM, and a resume delay of a few hundred milliseconds after five idle minutes.

**Where.** `docs/decisions/database-host.md` (prices with sources and dates), `docs/deploy.md` step 6.

## 14. Rate limits per process, and a single instance

**Decision.** The login throttle and the per-address widget limits count in the server process's memory. Production runs one API instance (`--max-instances=1`).

**Considered.** Counting in Postgres or Redis.

**Why.** One instance is plenty for one business, and in-memory counting is simple and fast. The edge (a Cloudflare rule) is the real rate limit once there is more traffic.

**Trade-off.** With several instances each would count on its own, so a password guesser would get several times the attempts. The counts must move to the database before the cap is raised.

**Where.** `backend/ridedesk/login_throttle.py`, `backend/ridedesk/rate_limit.py`, `docs/deploy.md` step 9.

## 15. Any model provider, through each vendor's own SDK

**Decision.** The LLM can be Claude, Gemini or an OpenAI model. `RIDEDESK_LLM_PROVIDER` picks the provider (`mock`, `anthropic`, `google` or `openai`) and `RIDEDESK_LLM_MODEL` names the model as `<provider>:<model>`, for example `google:gemini-3.5-flash-lite`. Each provider is a small adapter over the vendor's official SDK (`anthropic`, `google-genai`, `openai`) behind the same `LlmClient` interface. The public demo runs on Gemini's free tier. Claude stays the default model name.

**Considered.** One library over every provider, as issue #29 suggested: LiteLLM, Pydantic AI and Mozilla's any-llm.

**Why.** The call log depends on three things: one HTTP request per call, exact token counts, and a failure status the retry logic can trust (`timeout`, `rate_limited`, `refused`, `truncated` and the rest). Each official SDK gives all three directly. LiteLLM had malicious releases on PyPI twice in 2026 (1.82.7 and 1.82.8 on 24 March, 1.107.0 on 21 October), on a path that holds API keys. Pydantic AI retries a bad reply by itself, so one call can become two requests, and it pinned an older Gemini SDK. any-llm cannot tell a refusal or a cut-off reply from other errors. Gemini's free tier makes real AI in the demo cost nothing.

**Trade-off.** About 150 lines per provider, and a fourth provider means writing a fourth adapter. Each adapter maps its own errors, so a vendor that changes its error shapes needs an update here. **Google may use prompts sent with a free tier key to improve its products**, so a free key is only for the demo's made-up sample data, never for real customers. A paid key has no such use. Prices in the call log are paid list prices, so on the free tier they show what a call would cost, not what it did.

**Where.** `backend/ridedesk/adapters/llm.py` (Claude and the mock), `llm_google.py`, `llm_openai.py`, `registry.py`, the prefix check in `settings.py`, the prices in `ai_calls.py`. `backend/tests/test_llm_google.py` and `test_llm_openai.py` map every error to its status. The contract tests run against every provider whose key is set.
