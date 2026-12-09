# RideDesk

A booking and AI intake system for small service businesses. Customers book from a widget on the business's website; the owner runs everything else from their phone. Angular, FastAPI, Postgres and an LLM (Claude, Gemini or OpenAI). The first vertical is a car service; the business in this repo, "Example Car Service", is made up.

## For hiring managers

RideDesk is a full-stack system built as a series of small, reviewed pull requests, each with acceptance criteria, tests and proof.

- **Frontend:** Angular 22 with standalone components, signals, zoneless change detection and `OnPush` throughout, Angular Material (M3) on design tokens, mobile first at 375px. The booking widget is an Angular Element in Shadow DOM, one script of about 55 kB gzipped.
- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 and Alembic on Postgres, typed with mypy strict. Multi-tenant from the first table.
- **Applied AI:** a language model (Claude, Gemini or an OpenAI model, picked by env var) does four small jobs: it reads messy requests into booking fields, drafts replies to unusual requests, suggests flags, and writes an optional weekly summary. Code checks every answer, AI never sets a price, every call has a fallback, and every call is logged with its tokens, latency and cost. A 30-sample eval set and a per-field scoring command run against any of the three providers. The public demo runs on Gemini's free tier.
- **Engineering:** every external service sits behind an adapter with a mock, so no test needs an API key. Shared contract tests are written for each adapter; their live runs wait on provider keys. CI runs lint, types, unit and database tests, Playwright end to end, a Docker Compose smoke test and the production images on every PR.

The reasons behind each choice, with trade-offs and file paths: [`docs/design-decisions.md`](docs/design-decisions.md).

## For business owners

RideDesk takes bookings for you, day and night, and keeps you in charge of every one.

- Customers get an instant price estimate on your website and send a request. You approve it with one tap, and the confirmation goes out by email with your payment instructions.
- A phone booking takes seconds: type or dictate a note ("Mr. Smith, JFK pickup Fri 9pm, 4 people") and the form fills itself in. You check it and tap Book.
- Assign a driver in one tap and send them the ride details. Rides with no driver are flagged.
- Mark Zelle, Cash App or cash payments as paid, or take cards online through Stripe.
- See your week on one screen: bookings, revenue, payments by method and how fast you answer.
- Change prices, hours, payment handles and message wording yourself, in Settings.

## Architecture

```mermaid
flowchart TB
  subgraph browser["Browser"]
    widget["Booking widget<br/>Angular Element, Shadow DOM<br/>on the business's website"]
    dashboard["Owner dashboard<br/>Angular, Material"]
  end
  web["web service: nginx<br/>dashboard, widget script, /v1 proxy"]
  api["API: FastAPI"]
  db[("Postgres<br/>every row has business_id")]
  scheduler["Cloud Scheduler"]
  subgraph adapters["Adapters, each with a mock"]
    maps["Maps: Google Routes"]
    calendar["Calendar: the bookings table"]
    email["Email: Resend"]
    sms["SMS: off until a provider is chosen"]
    payments["Payments: Stripe"]
    llm["LLM: Claude, Gemini or OpenAI"]
  end
  dashboard -- "pages and /v1" --> web
  widget -- "script and public /v1 routes, CORS per business" --> web
  web -- "/v1" --> api
  api --> db
  scheduler -- "POST /v1/jobs/reminders" --> api
  api --> maps
  api --> calendar
  calendar --> db
  api --> email
  api --> sms
  api --> payments
  api --> llm
  payments -. "signed webhook" .-> web
```

In production the web service and the API run on Google Cloud Run (see [Deploy](#deploy)). Locally every adapter defaults to its mock, except the calendar, which uses the database.

## Feature tour

Screenshots at 375px, the width the owner uses on their phone. The data is made up.

| | |
|---|---|
| ![Login screen](img/readme/login.png) | ![Upcoming bookings with a "Needs a driver" badge and the quick-add box](img/readme/bookings.png) |
| **Login.** One owner per business, a session cookie the page's scripts cannot read. | **Bookings.** Upcoming rides, an Unassigned filter, and the quick-add box. |
| ![Quick-add form pre-filled from a typed note](img/readme/quick-add.png) | ![Booking detail with the assigned driver and the messages sent](img/readme/booking-detail.png) |
| **Quick-add.** A typed note becomes a pre-filled form; code prices it and checks the calendar. In this shot the parse answer is stubbed, since there is no live model key yet. | **Booking detail.** Assign a driver in one tap, send them the ride details, see every message sent. Payments are marked on the same screen. |
| ![Inbox with an online request waiting for approval](img/readme/inbox.png) | ![Settings, prices](img/readme/settings-prices.png) |
| **Inbox.** Online requests wait for approval, with the exact confirmation that will be sent. | **Settings.** Prices, payment methods, hours and message wording, validated before saving. |
| ![Weekly report](img/readme/weekly-report.png) | ![The booking widget on a plain web page, showing an instant estimate](img/readme/widget.png) |
| **Weekly report.** Bookings, revenue, payments by method, response time. Also as a PDF. | **Widget.** One script tag and one element on any website, with an instant estimate. |

## Run it locally

With Docker, three commands:

```bash
git clone https://github.com/MalTarDesigns/ridedesk.git && cd ridedesk
docker compose up -d --build --wait
docker compose exec backend python -m ridedesk.cli seed-demo --vertical car_service --sample-data   # asks for a password, 12 characters or more
```

Then open <http://localhost:4200> and log in as `owner@example.com`.

Without Docker (needs Python 3.12, [uv](https://docs.astral.sh/uv/), Node 24 from `frontend/.nvmrc`, and a Postgres 16 server with an empty `ridedesk` database):

```bash
cd backend && cp ../.env.example .env                    # then point RIDEDESK_DATABASE_URL at your Postgres
uv sync && uv run alembic upgrade head
uv run python -m ridedesk.cli seed-demo --vertical car_service --sample-data
uv run uvicorn --factory ridedesk.main:create_app        # the API on http://localhost:8000; leave it running
cd frontend && npm ci && npm start                       # in a second terminal, from the repo root: http://localhost:4200
```

- `--sample-data` fills every screen with made-up bookings, drivers, payments and a past week to report on. What it adds, and how to test each screen against it: [`docs/testing-guide.md`](docs/testing-guide.md).
- Every external service runs on its mock, so no API key is needed. The API docs are at <http://localhost:8000/v1/docs>.
- The session cookie is `Secure`. Chrome and Firefox accept it on `http://localhost`; Safari may not, so for local Safari set `RIDEDESK_SESSION_COOKIE_SECURE=false` on the backend.
- To create the owner of a real business, run `python -m ridedesk.cli create-owner --business <slug> --email <email>`. Each business has one owner, and an email owns one business. The password is read from a prompt, so it never lands in shell history or a file. Scripts and CI can set `RIDEDESK_OWNER_PASSWORD` instead; with Docker, pass `-e RIDEDESK_OWNER_PASSWORD` with no value so it is copied from your environment.
- The dashboard's dev server proxies `/v1` to `RIDEDESK_API_URL` (default `http://localhost:8000`), so the browser sees one origin and no CORS setup is needed.

The steps without Docker were run as written from a fresh clone on 3 December 2026: the API answered its health check, and the owner logged in through the dashboard. For the Docker path, CI's `compose-smoke` job starts the stack on every PR and checks that the API and the dashboard answer; seeding and logging in are not part of that job.

## Testing and CI

```bash
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy                    # strict
uv run pytest                  # needs RIDEDESK_TEST_DATABASE_URL, see .env.example

cd frontend                    # Node 24, see frontend/.nvmrc
npm ci
npm run lint && npm run format:check
npm test                       # unit tests (Vitest)
npm run build && npm run build:widget
npm run e2e                    # Playwright, against a running backend (see Dashboard below)
```

- **Backend tests run against real Postgres.** The suite creates its own throwaway database on the server named by `RIDEDESK_TEST_DATABASE_URL`, migrates it and drops it at the end. A test checks the models match the migrations.
- **Contract tests** (`backend/tests/contracts/`) run every implementation of an adapter against the same suite. The mocks run on every test run; a live provider runs only when its key is set, and no keys exist for this project yet, so the live runs are still to come. No test needs a key.
- **Rule checks as tests:** every table has `business_id` (`test_tenancy.py`), no core module names a vertical (`test_core_is_vertical_free.py`), and nothing reaches a customer before approval (`test_approval_gate.py`).
- **Playwright** (`frontend/e2e/`) drives the dashboard at 375px against a real backend, and the widget at 375px and 1280px on its own origin, so CORS is exercised for real.
- **CI** (`.github/workflows/ci.yml`) runs on every PR: `backend` (ruff, mypy, pytest), `frontend` (lint, format, unit tests, both builds, the widget as one file), `e2e` (Playwright), `compose-smoke` (`docker compose up`, health, dashboard and its proxy) and `prod-image` (hadolint, non-root, migrations and health from the production image, nginx headers and proxy, and that the web image refuses to start without its proxy settings).
- **Dependabot** (`.github/dependabot.yml`) opens weekly update PRs for the base images, pinned by digest, and the GitHub Actions, pinned by commit SHA.
- **Evals** (`.github/workflows/evals.yml`) run on manual trigger only, since they call the paid model.

## Design decisions

The short version. Each has its alternatives, trade-off and code paths in [`docs/design-decisions.md`](docs/design-decisions.md).

1. **Code first, AI only for messy input.** Pricing, availability, validation, flags, messages, payments and reports are plain code.
2. **AI never sets a price, and everything works when the AI fails.** Every AI feature has a fallback to the normal form or the template.
3. **The approval gate.** Nothing reaches a customer for an online request until the owner approves.
4. **Config-driven verticals.** Business rules live in YAML, validated by one schema; the core never names a vertical.
5. **Adapters with mocks and contract tests.** The app runs and every test passes with no API key.
6. **Multi-tenant:** `business_id` on every table, and a composite foreign key so a booking cannot take another business's driver.
7. **Idempotency wherever money or messages move.** A retry never records a payment twice or sends an email twice.
8. **The calendar is the database.** Confirming locks the business row, so two confirmations for one slot cannot both pass.
9. **Stacked pull requests,** one per story, merged in order.
10. **One Stripe account in v1.** Stripe Connect before a second business takes cards.
11. **Angular Material plus design tokens, mobile first.**
12. **The widget is an Angular Element in Shadow DOM,** so the website's CSS and the widget's stay apart.
13. **Neon instead of Cloud SQL,** awaiting the owner's approval: [`docs/decisions/database-host.md`](docs/decisions/database-host.md).
14. **Rate limits per process, and a single instance** in v1.

## Adding a vertical

A vertical is a kind of business. Its defaults are one YAML file in `backend/verticals/`, and a business picks it by name. The core is shaped around a ride (a vehicle, a pickup time, and a distance or hours), not around a car service, so a business that books vehicles fits without code. Here is a funeral home, which books its hearse and family limousines.

`backend/verticals/funeral_home.yaml`, the sections that differ (the rest follow `car_service.yaml`):

```yaml
placeholder: true

profile:
  name: Example Funeral Home
  contact: { phone: "+1 555 0150", email: arrangements@example.com }
  hours:
    - { day: mon, open: "08:00", close: "18:00" }
    # ... one row per day
  service_area: Example County

vehicle_classes:
  - { key: hearse, label: Hearse, passengers: 1, luggage: 0 }
  - { key: family_limo, label: Family limousine, passengers: 7, luggage: 2 }

trip_types:
  - { key: service, label: Funeral service and procession }
  - { key: transfer, label: Transfer }

form_fields:
  - { key: name, label: Family contact, type: text, required: true }
  - { key: phone, label: Phone, type: phone, required: true }
  - { key: email, label: Email, type: email, required: true }
  - { key: trip_type, label: Service, type: select, required: true, options: [service, transfer] }
  - { key: pickup, label: "Start (home, church or funeral home)", type: address, required: true }
  - { key: dropoff, label: Cemetery or destination, type: address, required: false }
  - { key: pickup_at, label: Date and time, type: datetime, required: true }
  - { key: passengers, label: Family members riding, type: number, required: false }
  - { key: vehicle_class, label: Vehicle, type: select, required: true, options: [hearse, family_limo] }
  - { key: hours, label: Hours, type: number, required: false }
  - { key: notes, label: Anything we should know, type: textarea, required: false }

pricing:
  currency: USD
  base_fare: { hearse: "250.00", family_limo: "175.00" }
  per_mile: "4.00"
  hourly: { rate: { hearse: "150.00", family_limo: "110.00" }, minimum_hours: 3 }
  gratuity_percent: "0"

agent:
  tone: calm, respectful and brief
  instructions: |
    You help a funeral home turn requests from families into booking fields.
    Never set or suggest a price. Report anything missing or unclear.
  suggestable_flags: [special_request, multi_stop]
```

Then create a business with `vertical: funeral_home`, or try it with `python -m ridedesk.cli seed-demo --vertical funeral_home` on a fresh database: an existing demo business keeps the vertical it was seeded with.

**What needs no code change:** the booking form, the widget and the dashboard form (both drawn from `form_fields`), validation, quotes from base fare, per mile and hourly rates, flags, the calendar, messages and their templates, payment methods, reminders, reports, the AI intake prompt (built from the form and `agent`), and Settings. The schema checks the file on load and names any bad field by its path.

**What would change:**

- **Different pricing.** A funeral home that sells packages at a fixed price needs a new rule: a field in `Pricing` (`backend/ridedesk/config/schema.py`), a function in `backend/ridedesk/pricing.py` and its tests. The car service rules (base fare plus per mile, hourly, airport flat rates) stay as they are.
- **Fixed keys.** Pricing and flags read the form keys `pickup_at`, `vehicle_class`, `pickup`, `dropoff`, `passengers`, `hours` and `airport` (`TripDetails` in `backend/ridedesk/quoting.py`), and the report groups by `trip_type`. A vertical that prices from other inputs needs those keys mapped in code.
- **Wording.** Some dashboard labels say "ride". A vertical that needs other words would move those labels into config.
- **Evals.** The eval samples are car service requests. A new vertical needs its own file, like `backend/evals/car_service.yaml`.
- **The vertical-free check** (`backend/tests/test_core_is_vertical_free.py`) picks up the new file name on its own, so the core cannot start naming `funeral_home` either.

## Adding a payment method

Zelle, Cash App, Venmo, cash and check need no code: each is a `payment_methods` entry in the config with `kind: manual`, a display name, instructions, and an optional handle, QR image URL and deposit percent. The owner turns them on and off and sets the handles in Settings.

A manual method that needs its own wording in the confirmation is a config entry plus one file dropped into `backend/ridedesk/adapters/manual/`. Every module in that package is imported on first use, and a module registers its methods in `METHODS`, a dict from the method key to an adapter:

```python
# backend/ridedesk/adapters/manual/bank_transfer.py
from ridedesk.adapters.manual.base import ManualMethod, PaymentDue
from ridedesk.config.schema import PaymentMethod


class BankTransfer:
    def instructions(self, method: PaymentMethod, due: PaymentDue) -> str:
        return (
            f"{method.display_name}: {method.instructions.strip()} "
            f"Use {due.reference} as the transfer reference."
        )


METHODS: dict[str, ManualMethod] = {"bank_transfer": BankTransfer()}
```

```yaml
payment_methods:
  - key: bank_transfer
    kind: manual
    display_name: Bank transfer
    instructions: Account details are on your invoice.
    enabled: true
```

Recording a payment by the new method then works like any other manual method. `backend/tests/test_manual_method_plugin.py` writes such a module to the package path and checks the confirmation uses it. Two modules claiming the same key is an error.

An online method (a card processor other than Stripe) is different: it implements the `PaymentProvider` interface in `backend/ridedesk/adapters/payments.py`, registers in `backend/ridedesk/adapters/registry.py`, and must pass `backend/tests/contracts/test_payments_contract.py`. Its webhook needs its own route, like `backend/ridedesk/api/v1/webhooks.py`.

## Using the API from another app

The widget and the dashboard are just two clients of a versioned REST API. Another app can use it the same way.

- **Versioning.** Every route is under `/v1`. Inside a version, changes are additive only (new endpoints, new optional fields, new response fields), and clients must ignore fields they do not know. A breaking change ships as `/v2` beside `/v1`. Details: [Versioning](#versioning). The OpenAPI document is at `/v1/openapi.json`.
- **Public routes** need no login. Three are for customers: `GET /v1/businesses/{id}/public-config`, `POST .../quotes` and `POST .../bookings` (an online request). They are rate limited per address (30 quotes a minute, 5 booking requests in 10 minutes), and a booking request answers with a receipt only: the booking number, the status and the estimated total.
- **Owner routes** need the owner's session cookie from `POST /v1/auth/login`, and answer 404 for another business's id. Owner writes from a browser on another origin are refused.
- **Machine routes:** `POST /v1/webhooks/stripe` (Stripe's signature) and `POST /v1/jobs/reminders` (the `X-RideDesk-Job-Secret` header).
- **CORS.** Only the three public routes answer cross-origin requests, only from the origins in the business's `widget.allowed_origins`, and never with credentials. A server-side app needs no CORS; a browser app on another site must have its origin added to that list.

Find the demo business's id (with Docker; without it, run the same query with `psql`):

```bash
BUSINESS=$(docker compose exec -T db psql -U ridedesk -tAc "select id from businesses where slug = 'demo'")
```

Ask for a quote. Nothing is saved:

```bash
curl -s -X POST "http://localhost:8000/v1/businesses/$BUSINESS/quotes" \
  -H 'Content-Type: application/json' \
  -d '{"pickup_at": "2027-01-15T09:00:00-05:00", "vehicle_class": "sedan", "airport": "JFK"}'
```

It answers with the itemised lines and a total, from the business's config. Send a booking request, which waits for the owner's approval:

```bash
curl -s -X POST "http://localhost:8000/v1/businesses/$BUSINESS/bookings" \
  -H 'Content-Type: application/json' \
  -d '{"fields": {"name": "Pat Example", "phone": "+1 555 0123", "email": "pat@example.com",
       "trip_type": "airport", "pickup": "1234 Example Ave, Brooklyn, NY",
       "pickup_at": "2027-01-15T09:00:00-05:00", "passengers": 2,
       "vehicle_class": "sedan", "airport": "JFK"}}'
```

It answers 201 with the receipt. A field that does not fit the business's form is a 422 naming the field, and a taken time is a 409.

## Eval results

No results yet. The parser has a 30-sample eval set and a command that prints a per-field accuracy table (see [Evals](#evals)), but it has not been run against a real model yet. A free Gemini key is enough for a first run (see [Evals](#evals)). The table goes here from the first run of the Evals workflow. With the mock adapter every call falls back, so the command runs in tests but its numbers mean nothing, and they are not shown.

## Cost per booking

Not computed yet: there are no real model calls to measure. Once there are, this is the AI cost per booking for one business over a period, from the logged calls:

```sql
-- psql: set the business and the period, then run the query.
\set business_id '00000000-0000-0000-0000-000000000000'
\set period_start '2027-01-01'
\set period_end '2027-02-01'

WITH calls AS (
  SELECT count(*) AS calls,
         count(*) FILTER (WHERE cost_usd IS NULL) AS calls_without_cost,
         coalesce(sum(cost_usd), 0) AS ai_cost_usd
  FROM ai_calls
  WHERE business_id = :'business_id'
    AND created_at >= :'period_start' AND created_at < :'period_end'
), booked AS (
  SELECT count(*) AS bookings
  FROM bookings
  WHERE business_id = :'business_id'
    AND created_at >= :'period_start' AND created_at < :'period_end'
)
SELECT calls.calls, calls.calls_without_cost, calls.ai_cost_usd, booked.bookings,
       round(calls.ai_cost_usd / nullif(booked.bookings, 0), 4) AS cost_per_booking_usd
FROM calls, booked;
```

- It counts every call in the period (parses, drafts, summaries, and failed attempts, which can still cost tokens) against every booking created in it, from either source.
- `calls_without_cost` counts calls whose cost is unknown (a model missing from the price table in `backend/ridedesk/ai_calls.py`, or no reply). If it is not zero, the cost is understated; add the model's price and read the number again.
- The period's dates are read in the database session's timezone.

## Deploy

Production runs on Google Cloud Run as two services, the API and the web service (nginx serving the dashboard and the widget, and proxying `/v1` to the API), with Cloud Scheduler calling the reminder job. `.github/workflows/deploy.yml` deploys on merge to `main`, and stays switched off until the repository variable `DEPLOY_ENABLED` is `true`. Details are in [Deploy details](#deploy-details) below.

Setup from an empty project, with every paid step marked: [`docs/deploy.md`](docs/deploy.md). Database host (Neon or Cloud SQL) and why: [`docs/decisions/database-host.md`](docs/decisions/database-host.md).

## Project status

Built as 20 stories, tracked in [`specs/ridedesk/backlog.md`](specs/ridedesk/backlog.md), each with a plan in `specs/ridedesk/`.

**Done:** S-1 to S-18 and S-20 are built, tested and merged. That covers the booking API and pricing, AI intake, the dashboard, quick-add, drivers, the inbox and approval gate, Settings, the widget, messages, manual and Stripe payments, reminders, the weekly report and its PDF, evals and the AI log, the production images and deploy workflow, and this README with the design decisions and the demo script. S-19 (the live embed on the business's website) waits on the items below.

**Waiting on:**

| What | Waiting on | Blocks |
|---|---|---|
| Approval of the database host | The owner | Creating anything paid, and the live deploy (S-18) |
| A Google Cloud project | The owner | The live deploy, and the reminder schedule's first run (S-18) |
| An LLM key: a free Gemini key for the demo, or a paid key (Anthropic, Gemini or OpenAI) for real customers | The owner | Real AI calls, the eval results table (S-17), cost per booking (S-20) |
| Google Maps, Resend and Stripe keys | The owner | Real distances, real email and card payments (mocks until then) |
| The website's address and platform | The business | The live embed (S-19) |
| Real prices, vehicles, hours and payment handles | The business | Go-live: the car service config is still placeholders (`placeholder: true`) |

## Demo

A timed, screen by screen script for a 2-minute video: [`docs/demo-script.md`](docs/demo-script.md).

## Reference

The detail behind each part, kept here for reviewers who want it.

### Configuration

Nothing about a particular business lives in code. Each business points at a **vertical**, a default config in `backend/verticals/<vertical>.yaml` (car service is the first). Its own changes are stored in the database and merged on top. The result is validated against one Pydantic schema (`backend/ridedesk/config/schema.py`), on load and before any change is saved. A bad value is reported by its path, for example `pricing.per_mile: Input should be a valid decimal`.

**Before deploying a stricter schema rule,** check every stored config against it. A rule that tightens (S-9 checks the contact email's format and bounds every price below 100,000) can reject overrides saved before it, and a business whose merged config fails cannot load its config, which means no quotes and no bookings. Run this against the production database with the new code, before switching traffic:

```bash
python -m ridedesk.cli check-configs   # names each failing business and field; exits 1 if any fail
```

Fix each reported business's overrides (or its vertical file), run it again until it exits 0, then deploy.

Every external service (maps, calendar, email, SMS, payments, the LLM) sits behind an interface in `backend/ridedesk/adapters/`, with a mock that needs no keys. `RIDEDESK_<SERVICE>_PROVIDER` picks the implementation, and every implementation must pass the same contract tests in `backend/tests/contracts/`.

#### Adapters

| Service | Providers | Production |
|---|---|---|
| Maps (`RIDEDESK_MAPS_PROVIDER`) | `mock`: made-up but stable distances. `google`: driving distance and time from the Google Routes API (`computeRoutes`, without live traffic), keyed by `RIDEDESK_GOOGLE_MAPS_API_KEY`. Routes are cached in process for an hour (512 at most), since each lookup is billed and the booking form asks again as the owner edits. | `google` |
| Calendar (`RIDEDESK_CALENDAR_PROVIDER`) | `database` (the default): availability comes from the bookings table, so nothing is lost on restart and no external calendar is needed. `mock`: in memory, for tests. | `database` |
| Email (`RIDEDESK_EMAIL_PROVIDER`) | `mock`: keeps an outbox in memory. `resend`: Resend's HTTP API, keyed by `RIDEDESK_RESEND_API_KEY` and sent from `RIDEDESK_EMAIL_FROM`. `disabled`: the channel is off and every send is refused. | `resend` |
| SMS (`RIDEDESK_SMS_PROVIDER`) | `mock`: keeps an outbox in memory. `disabled`: the channel is off and every send is refused. No real SMS provider yet. | `disabled` |
| Payments (`RIDEDESK_PAYMENTS_PROVIDER`) | `mock`: fake `https://pay.example.test/...` links. `stripe`: a Stripe Payment Link per confirmation, keyed by `RIDEDESK_STRIPE_SECRET_KEY`. See [Stripe test mode](#stripe-test-mode). | `stripe` |

- **Calendar.** A business is busy when one of its bookings in a holding status overlaps the ride window (pickup to `ride_ends_at`). Only `confirmed` holds time today: a request waiting for the owner does not, and declining or cancelling frees it. The set is `HOLDS_CALENDAR` in `backend/ridedesk/models/booking.py`. Code that creates or confirms a booking, or moves its pickup, sets the hold with `availability.hold_window(booking, window)` from the window it just checked. Checks see committed bookings only. The database calendar cannot block time that has no booking (an owner's day off, say).
- **Maps failures.** When there is no route, or the maps service errors or times out (3 seconds to connect, 10 to answer), the request is not lost. An hourly or airport flat-rate trip is priced as usual. A distance trip has no per-mile price: the quote endpoint answers 422 naming `distance` with a plain message for the customer ("We could not work out the distance. You can still send your request."), and a booking is saved without a quote and with a `missing_info` flag (`cannot quote without: distance`) for the owner to follow up. The reason goes to the log only: at ERROR for a refused key or spent quota (HTTP 401, 403, 429), at WARNING otherwise.
- **Keys.** A real provider whose key is missing stops the app at startup, and its live contract test is skipped. No test needs a key: the Google adapter's unit tests use a fake HTTP transport.

Email has one real provider, [Resend](https://resend.com/docs/api-reference/emails/send-email), called over plain HTTP with `httpx`. Set `RIDEDESK_EMAIL_PROVIDER=resend`, `RIDEDESK_RESEND_API_KEY` and `RIDEDESK_EMAIL_FROM` (a sender on a domain verified in Resend). Without the key the email contract tests skip Resend; with it they send to Resend's test inbox only. `RIDEDESK_ENV=production` refuses to start while email or SMS is still `mock`, so a customer never gets a confirmation that silently went nowhere. A channel with no real provider yet (SMS, for now) is set to `disabled` instead: production accepts it, and a send through it raises `MessageError` before anything is stored, the same as a missing recipient, so the owner is told and the dashboard can hide that channel.

### Messages

Confirmations and driver notifications are built from the business's config `templates` section: a subject and a body per message type, with `{name}` placeholders.

- A template may use any form field key (`{pickup}`, `{notes}`) and the standard variables: `business_name`, `business_phone`, `business_email`, `booking_number`, `pickup_at` and `pickup_time` (in the business timezone), `vehicle_label`, `quote_total` and `payment_instructions`. An optional field the customer left out is empty.
- An unknown variable is a config error, reported by path (`templates.confirmation.subject: unknown variable 'customer'`) when the vertical loads or an override is saved. Placeholders must be plain names: `{a.b}`, `{a[0]}` and format specs are refused.
- `backend/ridedesk/messages.py` renders, sends through the email or SMS adapter and stores every attempt in `messages` (channel, recipient, type, subject, body, `sent` or `failed`, the provider's id, `sent_at` and the error). A provider failure is stored and logged, never raised, because the booking change that asked for the message has already happened. The row is written in a session of its own, so the send functions never commit the caller's session and the record survives the caller's rollback. Each email carries its message id as Resend's `Idempotency-Key`, and a subject is always one line (whitespace and line breaks collapse to a space). A form field may not be named after a standard variable, except `pickup_at`.

The owner reads them with `GET /v1/businesses/{id}/bookings/{booking_id}/messages` (see the API table). A phone booking saved with `send_confirmation` sends the confirmation right after it is committed, and so does approving an online request (see the approval gate below).

### Payments

Card payments go through Stripe (see below). Zelle, Cash App, Venmo, cash and check are manual: the customer pays outside RideDesk and the owner records it.

- Each method in the config `payment_methods` section is turned on or off and has a display name, instructions, an optional handle, QR image URL (https only) and deposit percent, and whether it counts as instant. Only `manual` methods are marked paid by hand; `automatic` ones (card) are recorded by their provider.
- The confirmation's `{payment_instructions}` starts with the booking number as the payment reference for the memo, then one line per enabled manual method, with its handle, QR link and deposit amount (the deposit percent of the total, to the cent).
- A method's line is worded by a `ManualMethod` adapter (`backend/ridedesk/adapters/manual/`). The standard one words any method from its config, so Zelle, Cash App, Venmo, cash and check need no code. See [Adding a payment method](#adding-a-payment-method).
- Payments and refunds are rows in `payments` (method key, positive amount, currency, optional note, idempotency key). The status is worked out from them each time it is read: `unpaid`, `part_paid` (less than the deposit, or no deposit or price set), `deposit_paid` (at least the deposit), `paid_in_full` (net paid reaches the total) or `refunded` (paid, then all given back). The deposit is the largest one an enabled manual method asks for. A refund above what was paid is refused, with the booking row locked while that is checked, and a declined or cancelled booking takes refunds only.
- Each mark-paid submission carries a uuid idempotency key, unique per business, so a retry after a lost answer returns the first row instead of recording twice. A provider can use the same column for its event id.

On the booking detail screen the owner sees the status, total, paid, deposit, refunded, any credit (paid above the total) and the balance, and a form already filled in with the balance and the first enabled method, so the usual payment is one tap on "Mark paid". An amount above the balance gets a warning, not a block. When the connection drops mid-save, the screen reloads what is recorded before offering the retry.

#### Card payments with Stripe

A method of kind `automatic` (the car service config calls it `card`) that is turned on means "take cards online". When a confirmation is sent, each such method gets its own line with a payment link. The link charges the one deposit that holds the ride (`deposit_due()`, the largest deposit percent among the enabled methods), so paying it puts the booking at `deposit_paid`, or the whole total when no method asks for a deposit. A booking with no price yet gets no link. A preview of the message (the inbox) creates none and says "Card: a payment link is added when sent." If Stripe fails or times out (10 seconds, two retries), the line is left out and logged while the confirmation still goes out with the manual methods.

- **One Stripe account in v1.** Every business's payments go to the one platform Stripe account set by `RIDEDESK_STRIPE_SECRET_KEY`. That is right while RideDesk serves a single business. Before a second business turns card payments on, each business needs its own connected account (Stripe Connect), so its customers pay it and not the platform.
- **Why a Payment Link.** A Stripe [Checkout Session](https://docs.stripe.com/api/checkout/sessions/create) URL expires within 24 hours, and a confirmation is often read days before the ride. A [Payment Link](https://docs.stripe.com/api/payment-link/create) does not expire and takes the amount inline (nothing to set up in the Stripe Dashboard). Each one is created with `restrictions.completed_sessions.limit: 1`: Stripe [deactivates the link](https://docs.stripe.com/payment-links/customize) once one checkout through it has completed. Cards only, so a completed checkout means the money is in.
- **Links are kept and turned off.** Every link sent is stored in `payment_links` (its `plink_` id, booking, method and amount). Declining the booking, or turning the card method off in Settings, deactivates its links at Stripe (`active: false`), so the customer sees a "deactivated" page instead of paying.
- **The webhook.** `POST /v1/webhooks/stripe` refuses a missing or malformed `Stripe-Signature` header (it needs `t=` and `v1=`) before reading the body, reads at most 256 KiB (413 past it), and checks the signature over the raw bytes with the Stripe SDK (5 minute tolerance), 400 when it fails. A live-mode event is ignored outside production.
  - `checkout.session.completed`: the link must be one RideDesk stored, its metadata must name the same business and booking, and the amount and currency paid must be exactly the link's, in the business's currency. Then a `payments` row is recorded the same way as a manual payment.
  - `refund.created` and `refund.updated`: a succeeded refund of a payment taken through a RideDesk link becomes a refund row. Stripe says to listen to these, since `charge.refunded` does not carry the refund itself.
  - `charge.dispute.created`: the booking gets a `payment_disputed` flag. No row: the money is held, not gone.
  - A verified payment or refund that cannot be recorded (a wrong amount, a cancelled booking, a currency the business no longer uses, a refund above what is recorded) gets a `payment_unrecorded` flag on the booking, with the amount and the Stripe id, so the owner sees it on the booking and in the inbox. Every verified event is answered 200, since Stripe would only retry it.
- **Recorded once.** A payment is keyed `stripe:checkout:<checkout session id>` and a refund `stripe:refund:<refund id>` in `payments.idempotency_key` (unique per business), with the event id in the note. A retried event, or two events for one checkout, find the row and record nothing, and two deliveries racing each other still store one row: the loser answers "already recorded". The webhook is the only path that records a payment against an online method: mark paid refuses one, though the owner may record a refund against it.
- **No owner checks.** The webhook takes no session cookie and skips the owner Origin check: the caller is Stripe's server, and the signature is its only credential. It is also outside the widget's public rate limits and body cap, which only cover `/v1/businesses/{id}/...` public routes. In production the proxy can also accept only [Stripe's webhook IP addresses](https://docs.stripe.com/ips#webhook-notifications) (S-18).
- **Currencies.** Amounts go to Stripe in cents. A zero-decimal currency (JPY, say) or a three-decimal one (KWD, say) is refused with a clear error, since Stripe takes those in other units.

#### Stripe test mode

1. In the Stripe Dashboard, in test mode, copy the secret key (`sk_test_...`). A live key (`sk_live_`, `rk_live_`) stops the app unless `RIDEDESK_ENV=production`, so a laptop never charges a real card.
2. In `backend/.env` set `RIDEDESK_PAYMENTS_PROVIDER=stripe` and `RIDEDESK_STRIPE_SECRET_KEY`.
3. Forward webhooks to the local API with the [Stripe CLI](https://docs.stripe.com/stripe-cli), and put the `whsec_...` it prints in `RIDEDESK_STRIPE_WEBHOOK_SECRET`:

   ```bash
   stripe login
   stripe listen --forward-to localhost:8000/v1/webhooks/stripe
   ```

4. Turn the card method on for the business (`enabled: true` on `card` in its config overrides), send a confirmation, open its link and pay with the test card `4242 4242 4242 4242`, any future date and any CVC. The booking's payments show the card payment.

`stripe trigger checkout.session.completed` sends an event without RideDesk's metadata, so it is acknowledged and not recorded; pay a real test link instead. In production, add a webhook endpoint for `checkout.session.completed`, `refund.created`, `refund.updated` and `charge.dispute.created` in the Dashboard and use its signing secret. The SDK (`stripe` 17.x) pins API version `2026-11-18.endive`, and Stripe advises creating the endpoint with the same version.

No test calls Stripe. The adapter's tests use a fake client, the webhook tests sign fixtures with a test secret, and the payments contract suite runs against Stripe test mode only when `RIDEDESK_STRIPE_SECRET_KEY` is set.

### Reminders

Customers get a reminder before their ride, approved by the owner at first and automatic once the owner turns that on. The rules live in the config's `reminders` section (`hours_before`, `auto_send`) and the text in its `reminder` template.

- **The job.** `POST /v1/jobs/reminders` writes a reminder for every ride in a calendar-holding status (`HOLDS_CALENDAR`) whose pickup is within `hours_before` from now (at most 168, a week, which also bounds the job's scan). Times are stored in UTC, so the window is exact; the business timezone is used in the text the customer reads. It first retires pending reminders whose ride was cancelled or has started (stored `skipped` with the reason, their payment links turned off). It returns counts (`created`, `sent`, `failed`, `awaiting_approval`, `not_sendable`, `retired`) and logs no customer data. Cloud Scheduler calls it, for example every 15 minutes (S-18).
- **The guard.** The caller sends `X-RideDesk-Job-Secret`, compared in constant time with `RIDEDESK_JOB_SECRET`: 401 without the header (checked first, so it reveals nothing about the setup), 503 when no secret is set, 403 with a wrong one. Production refuses to start without a secret of at least 32 characters.
- **Approval or auto-send.** By default (`auto_send: false`) a reminder is stored `pending` and the owner sends or skips it from the inbox's "Reminders to approve" section. With `auto_send: true` it is sent at once and stored `sent` or `failed`, after the reminder is locked and checked again, so an owner's skip and the job's send cannot both happen. Approving renders the reminder again, so the customer gets the current wording and payment lines; the message keeps its id, which is the email's idempotency key. Skipping turns off the reminder's payment links (each link row records the message that carried it).
- **Never twice.** A partial unique index allows one `reminder` message per booking, whatever its status. The job locks each ride and reads it again before writing its reminder, and inserts the reminder before sending it, so a concurrent run moves on. Links made by text that is never sent are stored and turned off; one the provider will not turn off stays on record as active, for `deactivate_links` to retry. A failed reminder is not retried; the owner sees it in the booking's messages.
- A ride with no customer email, a deployment with email `disabled`, or a template that fails to render gets nothing stored, so the next run picks it up once that is fixed. A vertical without a `reminder` template sends no reminders.

Pending reminders are `messages` rows (status `pending`, then `sent`, `failed` or `skipped`), so the booking's message list shows them too. The design is in `specs/ridedesk/S-14-reminders/plan.md`.

### Weekly report

The owner's week on one screen (the Report tab), which also gives the case study its numbers. Every number is one plain SQL query in `backend/ridedesk/reports.py`, scoped to the business, and the tests check each one against seeded data.

- **The week** is an ISO week in the business's timezone, Monday 00:00 to the next Monday 00:00 local. Each end is converted to UTC on its own date, so a week across a DST change is 167 or 169 hours and a ride at 23:30 on Sunday stays in its week.
- **Bookings, estimated revenue, trip types, busiest days and rides per driver** count the rides on the books: bookings with pickup in the week whose status is `requested` or `confirmed`. Declined and cancelled bookings are left out. Estimated revenue sums `booking_total()`, the same amount payments use, and counts bookings with no price yet separately.
- **Collected, by method** sums the payments recorded in the week, less refunds, whichever week the ride is in, card payments and refunds from Stripe included. Each method also shows its refunds as a positive figure. Only rows in the business currency (`pricing.currency`) count, since another currency cannot be added to them.
- **Average response time** covers online requests received in the week that the owner has answered: `first_response_at` minus `created_at`. Phone bookings are left out, since the owner enters those directly. Requests still waiting are counted beside it.
- **Which sections show** comes from the config's `reports.metrics`.

**The AI summary is optional and asked for separately.** The report endpoint never calls the model, so it never waits on it. "Write a summary" asks the LLM adapter (logged to `ai_calls` with purpose `weekly_summary`) for two or three sentences, giving it only the computed numbers, never a booking's fields or any customer text. A summary that states a number the report does not hold is dropped: `backend/ridedesk/report_summary.py` compares every number in the text, outside ISO dates, with the numeric values of the facts, as decimals, so a figure that only appears inside a date does not pass. Asking again for an unchanged week reuses the last summary that passed, found in `ai_calls` by the same prompt, so it costs no second model call. A failed call or a dropped summary answers `summary: null`, and the screen says the summary is unavailable while the numbers stay.

**PDF export.** "Download PDF", just below the week bar, saves the shown week as `weekly-report-YYYY-Www.pdf` from `GET .../reports/weekly/pdf`. `backend/ridedesk/report_pdf.py` renders the same `WeeklyReport` the screen reads, in the screen's section order and with its labels, so the two cannot disagree on a number. The business name comes from the config and the branding colors draw the rules. A normal week is one A4 page; a long one runs on, with each heading kept with its first row and a footer (business, week, page number) on every page. Long names are cut short with `...` so a count always stays on its row. Money prints as on the screen for USD (`$1,234.50`); any other currency prints its ISO code and two decimals (`EUR 1,234.50`), where the screen uses the currency's symbol and minor units. The AI summary is not in the PDF, since it is not stored and the export never calls the model. It uses [fpdf2](https://py-pdf.github.io/fpdf2/) (LGPL-3.0, used unmodified): pure Python with wheel-only dependencies, so the Docker image needs no extra OS packages, and simpler than ReportLab for rows of figures. The built-in PDF font covers Latin-1, so any other character prints as `?`. Tests read the PDF back with pypdf, a dev dependency: the production image (S-18) must install with `uv sync --frozen --no-dev` so test-only packages stay out of it.

### API

Every endpoint lives under a version prefix, and each business's resources sit under its id:

| Endpoint | Does |
|---|---|
| `POST /v1/businesses/{id}/quotes` | Prices a trip from the business's config: base fare and per mile (distance from the maps adapter), hourly with a minimum, airport flat rates, an after-hours surcharge and gratuity. Returns itemised lines and a total. Saves nothing. |
| `POST /v1/businesses/{id}/bookings` | Checks the fields against the business's configured form, checks the calendar (409 when the time is taken), prices the trip, computes rule-based flags and saves the booking as `requested`. Online bookings are public; phone bookings are the owner's (see below). The business's owner gets the whole booking back; anyone else gets a receipt with only the booking number, the status and the estimated total, never flags, their reasons or the stored fields. |
| `POST /v1/businesses/{id}/intake/parse` | Reads free text ("Mr. Smith, JFK pickup Fri 9pm, 4 people plus golf bags") into the business's form fields, with a confidence for each, plus the required fields that are missing and the ones that need checking. Books nothing. See [AI intake](#ai-intake). |
| `GET /v1/businesses/{id}/public-config` | What the booking widget draws: the business name, branding and form fields (select options with their labels), plus `quote_fields`, the keys the quote reads. Nothing else: no prices, payment details, contact details or templates. Public. |
| `POST /v1/auth/login`, `POST /v1/auth/logout`, `GET /v1/auth/me` | The owner's session. Login answers 204 and sets an `HttpOnly`, `SameSite=Lax` cookie, or 401 with one message whatever was wrong. |
| `GET /v1/businesses/{id}/bookings` | The owner's bookings by pickup time, optionally within `start` and `end`, or only live rides with no driver or a deactivated one (`unassigned=true`). Owner only. |
| `GET /v1/businesses/{id}/bookings/{booking_id}` | One booking with its fields, quote, flags and timestamps. Owner only. |
| `GET /v1/businesses/{id}/bookings/{booking_id}/messages` | Every email and SMS sent about the booking, newest first: channel, recipient, type, subject, body, `sent` or `failed`, the provider's id, `sent_at` and the error. Owner only. |
| `GET /v1/businesses/{id}/booking-form` | The business's form fields (key, label, type, required, options), the labels of options that are config keys (a vehicle class or trip type), and the currency, so the dashboard draws its booking form from config and shows answers by their labels. Owner only. |
| `POST /v1/businesses/{id}/bookings/preview` | Takes the same trip details as `/quotes` and answers with the quote (or what pricing still needs) and whether the calendar is free. Saves nothing. Owner only. |
| `GET`, `POST /v1/businesses/{id}/drivers`, `PUT .../drivers/{driver_id}` | The owner's drivers (name, phone, optional email, active). `PUT` saves the whole driver, which is also how one is deactivated or reactivated, and answers how many upcoming rides the driver is still on. There is no delete, so past rides keep their driver. Owner only. |
| `PUT /v1/businesses/{id}/bookings/{booking_id}/driver` | `{"driver_id": ...}` assigns or changes the ride's driver, `null` takes the driver off. Another business's driver, or an inactive one, is a 422 on `driver_id`. Owner only. |
| `POST /v1/businesses/{id}/bookings/{booking_id}/driver/details` | `{"channel": "sms" or "email"}` sends the assigned driver the `driver_assignment` template and stores the message. Answers `{sent, problem}`: a driver with no contact on that channel, a channel turned off, or a provider failure is `sent: false` with a fixed sentence for the owner (the provider's own error stays in the stored message), never an error. 409 when the ride has no driver, its driver is deactivated, or it is past, declined or cancelled. Owner only. |
| `GET /v1/businesses/{id}/inbox` | Online requests waiting for the owner, soonest pickup first, each with its flags, quote, the confirmation exactly as approval would send it, and any AI suggestion. The dashboard edits a request with the form from `GET .../booking-form`. Owner only. |
| `POST /v1/businesses/{id}/bookings/{booking_id}/approve` | Confirms a `requested` booking, optionally with the owner's edited `fields` (checked, repriced and reflagged like a new request). Re-checks the calendar (409 when the time has gone), holds it, then emails the confirmation and answers with `confirmation: {sent, problem}`. Owner only. |
| `POST /v1/businesses/{id}/bookings/{booking_id}/decline` | Declines a `requested` booking. Sends nothing. Owner only. |
| `GET`, `PUT /v1/businesses/{id}/settings` | The owner's Settings: prices, payment method handles (and whether each method is on), business hours and message templates, and nothing else. A save is validated as the whole merged config, including the template variable check, before anything is written (422 at the field, old config kept). It carries the `version` it loaded, so a save from an older one is a 409 instead of a silent overwrite. Owner only. |
| `GET /v1/businesses/{id}/bookings/{booking_id}/payments` | The booking's payment status, total, paid, balance, deposit, refunded, credit, recorded payments (newest first) and the manual methods to pick from. Owner only. |
| `POST /v1/businesses/{id}/bookings/{booking_id}/payments` | Records a payment received or a refund given (`kind`, `method`, `amount`, optional `note`, and an `idempotency_key` uuid) and returns the new summary. A repeated key returns the first payment. 422 names the field for an unknown or non-manual method, a bad amount, a refund above what was paid, or a new payment on a declined or cancelled booking. Owner only. |
| `POST /v1/webhooks/stripe` | Stripe's events. Verifies the signature, then records a completed card payment or a refund against its booking once, and flags disputes. No owner session. See [Card payments with Stripe](#card-payments-with-stripe). |
| `GET /v1/businesses/{id}/reminders` | Reminders waiting for approval, for rides still coming up, soonest first. Owner only. |
| `POST /v1/businesses/{id}/reminders/{reminder_id}/approve`, `.../skip` | Sends the reminder (answering `sent` or `failed`) or marks it `skipped`. 409 when it is no longer pending, the ride was cancelled or has started, or email is off. Owner only. |
| `POST /v1/jobs/reminders` | Runs the reminder job. Needs the `X-RideDesk-Job-Secret` header, not an owner session. See [Reminders](#reminders). |
| `GET /v1/businesses/{id}/reports/weekly?week=YYYY-Www` | The weekly report for an ISO week in the business's timezone (this week when `week` is left out). 422 on a malformed week. Owner only. See [Weekly report](#weekly-report). |
| `GET /v1/businesses/{id}/reports/weekly/pdf?week=YYYY-Www` | The same report as a PDF download (`application/pdf`, `attachment; filename="weekly-report-YYYY-Www.pdf"`), without the AI summary. Owner only. |
| `POST /v1/businesses/{id}/reports/weekly/summary?week=YYYY-Www` | A plain-English summary of that report from the LLM, or `summary: null` with `fallback: true` when none could be written. Owner only. |
| `GET /v1/businesses/{id}/ai-calls?purpose=&status=&limit=&offset=` | The business's AI calls, newest first: purpose, status, model, tokens, latency and cost (`null` when the model is not in the price table or no reply came back), with the `total` for paging. No prompts or replies, so the list carries no customer details. 422 on an unknown status or an offset above 1,000,000. Owner only. |
| `GET /v1/businesses/{id}/ai-calls/{call_id}` | One AI call with its prompts, raw reply and error. Owner only, so it is sent with `Cache-Control: private, no-store` like every owner route. See [AI intake](#ai-intake). |

Owner-only routes answer 401 without a session, and 404 for another business's id, so other tenants' ids are not confirmed to exist. The session is a random token in an `HttpOnly` cookie, and only its SHA-256 is stored, and logging in again ends the session the browser held before. Trade-off: unlike a JWT in `localStorage`, a script cannot read it, so an XSS bug cannot steal the session, and logout really ends it; the cost is one database read per request.

Login and owner writes have three more guards:

- **Throttling.** 10 failed logins in 15 minutes for one email, or from one address, give 429 with `Retry-After` until the oldest failure is 15 minutes old. At most 4 password hashes run at once, so a burst of logins queues instead of exhausting memory. The counts live in each server process's memory, which is enough for one small instance; with several instances they would need to move to the database (S-18).
- **Cross-site requests.** `SameSite=Lax` already stops other sites sending the cookie on a POST. On top of that, owner writes refuse a browser `Origin` from another host (403), and bodies must be JSON (422 otherwise), which a plain HTML form cannot send.
- **No caching of owner data.** Every response from an owner route, refusals included, carries `Cache-Control: private, no-store`, so neither the browser cache nor a CDN in front of the API keeps a copy. A middleware sets it on any route that depends on `get_current_owner`, so a new owner route is covered without a list to update. Public routes are left alone. Online booking requests stay open to any origin, since the widget posts from the business's own website.
- **Timezones.** The list's `start` and `end` must carry a timezone (422 otherwise), so an instant means the same thing on every server.

Pricing is plain code (`backend/ridedesk/pricing.py`, pure functions, `Decimal` money). AI never sets a price. A request that cannot be priced, for example one with no drop-off, is still saved, without a quote and with a `missing_info` flag, so the owner can follow up. Flags (`large_group`, `last_minute`, `long_distance`, `after_hours`, `missing_info`) take their thresholds from the business's config, and each is stored with a short reason.

A `pickup_at` with an offset keeps its instant; one without is read in the business's timezone. A local time the clocks skip (spring forward) is a 422 on `pickup_at`, and one they repeat (fall back) is read as the first of the two. A phone booking (`source: phone`) is the owner's: it needs the owner's login (401 without it, 404 for another business). It is saved as `confirmed`, with no approval step, because the owner is the one approving. Two fields are the owner's alone, and an online request that sends either is a 422: `price`, the owner's own price, which wins over the quote (the quote is kept beside it and the difference is written to the log), and `send_confirmation`, the owner's choice to email the customer a confirmation. The email goes out after the booking is committed, and its outcome is in the response as `confirmation` (`sent`, and the `problem` when it did not go out: no customer email, email turned off, or a fixed line for a provider or unexpected failure, whose detail stays in the message row and the logs). A failed confirmation never undoes the booking, and the dashboard says "Booked, but the confirmation was not sent: <reason>". When the owner set a price, the confirmation quotes that price. A confirmed booking holds the calendar, so for one the calendar check and the save run under a lock on the business row, and two saves for one slot cannot both see it free. Every booking response carries the business `currency`, which the owner's price is in.

Every booking carries `needs_driver`, worked out when it is read: true for a requested or confirmed ride with no driver (or a deactivated one) whose pickup is after now and within `drivers.warning_hours` (24 by default, from the config). The window is elapsed time, so across a daylight saving change 24 hours stays 24 real hours. A booking's `(driver_id, business_id)` references the driver's `(id, business_id)`, so the database itself refuses a driver from another business.

Settings saves store each of the four sections in full in the business's overrides, because lists (payment methods, opening hours) replace whole when overrides merge. Once the owner saves, those sections are the owner's, and later changes to the vertical's defaults for them no longer reach that business; every other section still follows the vertical. Payment method keys cannot be renamed or removed there, because payment records refer to them.

Validation errors are 422 responses in FastAPI's own shape, a list of `{loc, msg, type}`, with form problems at `["body", "fields", "<field key>"]`. The OpenAPI document is at `/v1/openapi.json`, browsable at `/v1/docs`.

#### The approval gate

Nothing reaches a customer until the owner approves. Approval is the only code path that sends anything for an online request: once the booking is committed as `confirmed`, it emails the confirmation through `send_booking_confirmation`, at most once per booking. A send that fails does not undo the approval; the response says why it did not go, in fixed wording. `tests/test_approval_gate.py` walks a request through every other path and checks the `messages` table and the email and SMS outboxes stay empty, then that approval sends exactly one confirmation. Approve and decline record `first_response_at` (approve also `approved_at`) for response-time reports, and only a `requested` booking can be acted on (409 otherwise). A request does not hold the calendar, so approval works out the ride window again, re-checks it with the business row locked, and stores it on the booking through `hold_window` (two approvals for one slot cannot both confirm, and a request saved while maps was down gets its real length). The booking detail screen has the same approve, edit and decline actions for a request, and a Messages section listing what was sent and when.

For an online request that matches the business's `agent.unusual` rules (chosen rule-based flags, or anything typed in a free-text field), the model drafts a reply and suggests flags from `agent.suggestable_flags` in a background task after the response, so the customer never waits on the model. Both are stored apart from the booking (`ai_suggestion`) and shown as suggestions: never sent, never merged into the booking's flags. Unknown flags are dropped in code, a draft that names an amount of money is withheld, and when the call fails the inbox says so and the owner replies from the template.

#### Versioning

- **The major version is in the path** (`/v1`). Clients such as the booking widget and other businesses' apps pin to it, and it is visible in every log line and support request.
- **Inside a version, changes are additive only:** new endpoints, new optional request fields, new response fields. Clients must ignore response fields they do not know. Renaming or removing a field, making an optional field required, or changing what a status code means is a breaking change.
- **A breaking change ships as `/v2`** beside `/v1`. Each version is its own router package (`backend/ridedesk/api/v1/`) over the same core, so the old version keeps working while clients move. `/v1` is retired only after its callers have moved, with a `Deprecation` header and a date announced first.
- Each version publishes its own OpenAPI document (`/v1/openapi.json`).

### AI intake

The model does four small jobs: it reads a free-text request into booking fields, drafts a reply for an unusual online request, suggests flags, and writes an optional two or three sentence summary of the weekly report. This section covers the first. Everything around that call is plain code (`backend/ridedesk/intake.py`).

- **Only the owner may call it.** Each parse is a paid model call, so the endpoint needs the owner's session: 401 without it, 404 for another business, like phone bookings.
- **The form is the schema.** The prompt lists the business's configured `form_fields`, and the model answers in one fixed shape (key, value, confidence). Code then checks each value against its field exactly as a submitted booking is checked. A value that does not fit, a value below 0.6 confidence, or a field the model calls ambiguous is listed in `unclear` for the owner to check. Keys that are not on the form are dropped.
- **AI never sets a price.** The prompt forbids it, and price is not a form field, so a price in the text cannot reach the booking.
- **Relative dates use the business's timezone.** The request carries the current local date and weekday from `businesses.timezone`, and the model's answer is read as local time in that zone.
- **The request text is data.** It is fenced in `<request>` tags, any such tag inside the text is escaped so it cannot end the fence, and the prompt tells the model to ignore instructions in it.
- **Failure is normal.** A reply that is not valid JSON, or does not fit the schema, is retried once. Nothing else is retried, and no provider SDK makes retries of its own. After that, or after any other failure, the endpoint still answers 200 with `fallback: true`, no fields, and every required field listed as missing, so the owner fills in the form by hand.
- **Every call is logged** to `ai_calls`: the prompts, the raw reply, tokens, latency, cost in USD (from a per-model price table in `backend/ridedesk/ai_calls.py`) and a status (`ok`, `invalid_output`, `truncated`, `timeout`, `refused`, `config_error`, `bad_request`, `rate_limited`, `error`). A failed attempt is logged too, since it can still cost tokens, along with the HTTP status and the provider's error type, and a warning goes to the server log. When no reply came back, tokens and cost are null rather than zero. The prompts and replies hold customer details, so every read of `ai_calls` is scoped to its business, only the owner can read them (in the dashboard's AI log), and they are never written to the server log. They are kept for now: purging or redacting them after a set number of days is a planned follow-up (see the S-17 plan).

The mock LLM is the default, and every test uses it. To call a real model, set the provider, the model as `<provider>:<model>`, and that provider's key. `RIDEDESK_LLM_TIMEOUT_SECONDS` bounds the wait (default 20).

| Provider | `RIDEDESK_LLM_PROVIDER` | `RIDEDESK_LLM_MODEL` | Key |
|---|---|---|---|
| Claude | `anthropic` | `anthropic:claude-sonnet-5-5` (a bare `claude-sonnet-5-5` still works) | `RIDEDESK_ANTHROPIC_API_KEY` |
| Gemini | `google` | `google:gemini-3.5-flash-lite` | `RIDEDESK_GEMINI_API_KEY` |
| OpenAI | `openai` | `openai:<model>` | `RIDEDESK_OPENAI_API_KEY` |

A model prefix that does not match the provider, or an unknown prefix, stops the app at startup with a message saying what to set. Each provider uses the vendor's own SDK with its retries off, so one logged call is one request. Why there is no shared library: [design decision 15](docs/design-decisions.md#15-any-model-provider-through-each-vendors-own-sdk).

**Running the demo for free.** Gemini's free tier needs only a Google account: create a key at https://aistudio.google.com/apikey and set `RIDEDESK_LLM_PROVIDER=google`, `RIDEDESK_LLM_MODEL=google:gemini-3.5-flash-lite` and `RIDEDESK_GEMINI_API_KEY`. Two limits come with it. Google may use prompts sent with a free key to improve its products, so use one with the made-up sample data only, never with real customers. That includes the booking widget: online requests are sent to the model for drafts, so a public demo on a free key must tell visitors not to enter real details (see [`docs/deploy.md`](docs/deploy.md), "A public demo on a free Gemini key"). And the free tier has daily request limits (shown for your project in AI Studio): past them, calls fail as `rate_limited` and each feature takes its normal fallback until the limit resets at midnight Pacific time. The AI log still shows a cost for each call: the paid list price, so cost per booking can be judged before paying for anything.

#### Evals

The parser is measured on 30 hand-labelled requests in `backend/evals/car_service.yaml`: shorthand, typos, relative dates, missing fields, multiple stops, price and payment mentioned or not, and spam. Each sample lists the fields it should produce and the required fields it should report missing. The file fixes "now" and the timezone, so "tomorrow" means the same date on every run.

```bash
cd backend
RIDEDESK_LLM_PROVIDER=google RIDEDESK_LLM_MODEL=google:gemini-3.5-flash-lite \
  RIDEDESK_GEMINI_API_KEY=... uv run python -m ridedesk.evals evals/car_service.yaml
```

The samples go through the real parse service, as the endpoint calls it, and the command prints accuracy per field as a Markdown table, the share of samples with the right missing list and the right unclear list, token use, cost, and every miss. No database is needed. With the default mock provider every call falls back, so the command still runs: it scores 0% on fields, and the two lists match only where the fallback's answer happens to be right: the missing list on spam, the unclear list on every sample that expects nothing unclear. That is how the tests smoke-test it.

Scoring rules, unit-tested in `backend/tests/test_evals.py`: datetimes match on the same instant, numbers by value, select values and emails ignoring case, phones on digits (the last 10 for a North American number), and text and addresses on the expected words in order plus at most four extra words such as the city and ZIP (a sample can list several accepted answers, such as "JFK T4" and "JFK Terminal 4"). A sample's missing list (required fields the text does not give) and unclear list (fields it mentions but leaves ambiguous) are each scored on their own. Residential addresses in the samples are invented. A field counts only when the sample expects it or the parse returns it, so absent optional fields do not pad the score. Free-text notes are not scored.

The **Evals** GitHub Actions workflow runs the same command on manual trigger only. Its `model` input takes `<provider>:<model>` (default `anthropic:claude-sonnet-5-5`), so models can be compared on the same samples. It passes only that provider's key, from the `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `OPENAI_API_KEY` repository secret, and posts the report to the run summary. Results: see [Eval results](#eval-results).

### Dashboard

The owner's app is an Angular workspace in `frontend/`: standalone components, signals, the built-in control flow, strict TypeScript, zoneless change detection and `OnPush` throughout. It has a login screen, the upcoming bookings list (with an All or Unassigned filter kept in the URL, and a "Needs a driver" badge), a month calendar, a booking detail screen where one tap on a driver assigns them and another sends them the ride details by text or email, the inbox, where the owner approves, edits then approves, or declines online requests and sends or skips the reminders waiting for approval, the weekly report, and Settings: prices, payment methods, business hours, messages and the driver list, one page each, plus the AI log (every model call with its cost, filterable by purpose and status, with a detail view of the prompts and reply). The AI log sits under Settings as an owner tool rather than a sixth tab, which would not fit at 375px. `BookingsApi` is the typed client for the endpoints above.

**UI library: Angular Material (M3), not Tailwind.** Material is the standard component library on Angular teams, and its components come accessible out of the box: labelled form fields, focus handling and keyboard support that would otherwise be written by hand. Tailwind gives styling only, so each of those would be ours to build and test.

**Mobile first, from design tokens.** The owner works from their phone, so every screen is designed at 375px first and widened with `min-width` media queries only, with touch targets of at least 44px. Every color, spacing step, radius, font size and shadow is a `--rd-*` custom property in `frontend/src/styles/_tokens.scss`, and the Material theme reads its system colors from the same properties. Component styles use tokens only, no raw hex or pixel values. The booking widget sets a business's own branding on the same tokens, so one build serves every business.

**Phone bookings in seconds.** The home screen has a quick-add box: the owner types or dictates the booking ("Mr. Smith, JFK pickup Fri 9pm, 4 people, Escalade") and taps "Fill in the form". The note goes to the AI intake parser, and the booking form opens pre-filled, with fields the parser was unsure of (listed as unclear, or below 0.6 confidence) marked "Check this" and required fields it did not find marked "Not in your note". The form is drawn from the business's configured fields, shows the itemised quote and whether the calendar is free as the owner types, and takes the owner's own price, showing the difference from the quote. When the parser fails or AI is off, the same form opens with the note kept in the notes field, and "Enter by hand" opens it empty without any AI call. The mic button uses the browser's Web Speech API and is not shown where the browser has none. The note travels to the form in memory, not in the URL, so customer details stay out of browser history.

The dev server proxies `/v1` (`frontend/proxy.conf.mjs`) and keeps the browser's `Host` header, so the browser sees one origin, the session cookie is same-origin, the API's origin check passes, and no CORS setup is needed.

The Playwright test logs in at 375px against a real backend seeded with `seed-demo`, books two rides through the public API, then checks the list, the calendar and the detail screen. Seed with `RIDEDESK_OWNER_PASSWORD` set to the same value as `E2E_OWNER_PASSWORD` (the test defaults to `demo-password-123`), start the backend, then run `npm run e2e`. Another spec adds a driver in Settings, finds a ride due in three hours under the Unassigned filter, assigns the driver from the detail screen in one tap, then sends them the ride details by text. A third covers the booking form: manual entry with no AI call, the AI failure path (the backend's mock LLM falls back), and quick-add with the parse answer stubbed in the browser, since the mock LLM cannot be scripted from outside the backend. The inbox spec approves, edits then approves, and declines requests, and checks them against the API afterwards. The settings spec changes a price and a handle and checks the next quote, checks a rejected value is shown under its field and not saved, and checks a second tab with older settings gets a conflict instead of overwriting. The mark-paid spec (`e2e/mark-paid.spec.ts`) records a deposit, the balance and a refund on one booking. The reminders spec (`e2e/reminders.spec.ts`) confirms two rides due within the day, calls `POST /v1/jobs/reminders` with the job secret, then sends one reminder and skips the other from the inbox; start the backend with `RIDEDESK_JOB_SECRET` set to the same value as `E2E_JOB_SECRET` (both default to `e2e-job-secret` in the test and CI). The weekly report spec (`e2e/weekly-report.spec.ts`) books two rides in a week about nine weeks out, checks the report screen against the API's numbers, downloads the PDF export, moves between weeks, and asks for a summary that fails (the mock adapter has no reply), with the numbers still on screen. The AI log spec (`e2e/ai-calls.spec.ts`) parses a request through the API (the mock fails, so the attempt is logged as an error), finds it in Settings, AI log, filters by status, and opens it to read the prompt. Set `E2E_SCREENSHOT_DIR` to save a screenshot of each screen.

### Booking widget

Any website adds booking with one script tag and one element:

```html
<script type="module" src="https://<where the API is>/ridedesk-widget.js"></script>
<ridedesk-booking-widget business-id="<the business id>"></ridedesk-booking-widget>
```

The script is `frontend/dist/widget/browser/main.js` from `npm run build:widget`. In production the web service serves it as `/ridedesk-widget.js` (see [Deploy details](#deploy-details)). It must load with `type="module"`. The widget calls the API on the origin the script came from; add `api-url="https://api.example.com"` when the script is hosted somewhere else. Use `https` for `api-url`: the customer's details travel in the request, and a secure page cannot call plain `http` anyway.

- **One build for every business.** At load the widget reads `GET /v1/businesses/{id}/public-config` and draws that business's name, logo, colors, font and form. The colors and font are written onto the same `--rd-*` design tokens as the dashboard, and text on the primary color is black or white, whichever has the higher contrast.
- **Instant estimate, then a request.** Once the trip details are in, the widget asks the quote endpoint (after a 400 ms pause in typing) and shows the itemised estimate, marked as an estimate the owner confirms. Submit saves the booking as `requested` for the owner to approve and shows "Request received" with the booking number. A rejected field shows its message under the field; a taken time asks for another. When the distance cannot be worked out, the widget shows the API's customer-safe message and the request can still be sent.
- **Styles stay apart.** It is an Angular Element (`@angular/elements`) with Shadow DOM, so the page's selectors cannot reach inside and the widget's cannot reach out. `:host { all: initial !important }` stops inherited fonts and colors and the page's `*` rules, and sizes are in `em`, so a page's `html { font-size }` cannot rescale it while the visitor's own browser font size still applies. Plain HTML controls rather than Angular Material: Material's select and datepicker open in an overlay on `document.body`, outside the shadow root, and would roughly double the bundle.
- **CORS per business.** Each business lists its websites in its config, `widget.allowed_origins` (for example `["https://www.example.com"]`), set as an override at onboarding. Only the three widget routes answer cross-origin requests, only from those origins, and never with credentials, so the owner's session cookie is never usable from another site. Online requests are exempt from the owner routes' Origin check by design; the owner's own writes from another site are still refused. `RIDEDESK_CORS_DEV_ORIGINS` adds origins for every business. It is empty unless set; `.env.example`, Docker Compose and the CI end-to-end job set the local test pages (`http://localhost:4300`, `http://127.0.0.1:4300`). Allowed origins are cached for 60 seconds, so a change takes up to a minute. Every response on these routes carries `Vary: Origin`.
- **Abuse controls.** Per address: 30 quotes a minute, 5 booking requests in 10 minutes and 60 preflights a minute, each answered 429 with `Retry-After`. Per business: at most `widget.daily_booking_limit` online requests a day (default 200, counted in the database) and 20 AI drafts an hour, after which an unusual request reaches the owner without a draft. Public request bodies are capped at 32 KB. A hidden honeypot field in the form gets bots a made-up receipt, and nothing is stored. The business's owner, logged in on their own site, is never limited. The per-address and AI limits are kept in the process's memory, so they are per instance: right for v1's single instance, and a backstop once more run. Go-live items: a Cloudflare rate-limit rule in front of the public routes, Turnstile on the form, and a Google Maps key restricted to the API with a daily quota and a budget alert (see the go-live checklist in `docs/deploy.md`).
- **Customers get a receipt.** A booking request answers with the booking number, the status and the estimated total. The full booking goes back only to the business's owner, logged in and on their own site (the same rule as the owner routes' Origin check).
- **Bundle size:** one file of 167,072 bytes, 55,005 bytes gzipped (`gzip -c`, measured on 3 December 2026), holding Angular core and Elements without zone.js. The build warns at 250 kB and fails at 400 kB, and CI checks it is a single file.

Test pages live in `frontend/projects/widget/test-pages/`: `plain.html`, and `hostile.html` with deliberately aggressive global CSS. Replace `BUSINESS_ID` to try them by hand, serving `frontend/` with `python3 -m http.server 4300 --bind 127.0.0.1`. Start the backend with `RIDEDESK_CORS_DEV_ORIGINS` set as in `.env.example`, or the pages' calls are refused. The Playwright tests (`frontend/e2e/widget.spec.ts`, at 375px and 1280px) serve them on their own origin so CORS is exercised for real, book end to end through the embedded widget, and check that the hostile page changes no computed style inside the widget and that the widget changes none outside it.

### Deploy details

Production runs on Google Cloud Run as two services. `backend/Dockerfile.prod` is the API (multi-stage, non-root, listens on `$PORT`, `RIDEDESK_ENV=production` baked in). `frontend/Dockerfile.prod` builds the dashboard and the widget and serves them from nginx as non-root: client-side routes fall back to `index.html`, the widget is at `/ridedesk-widget.js` with `Access-Control-Allow-Origin: *` and a five-minute cache, every response carries a Content Security Policy and other security headers, and `/v1/` is proxied to the API so the browser sees one origin. The web image refuses to start without `API_UPSTREAM` and `PROXY_SECRET`, so a misconfigured revision fails its deploy. CI builds both images on every PR, migrates a database with the API image, and checks the health endpoint, the dashboard fallback, the widget headers and the proxy.

`.github/workflows/deploy.yml` deploys on merge to `main`: build and push to Artifact Registry, run `alembic upgrade head` and then `check-configs` as a Cloud Run job (a config that no longer validates stops the deploy), roll out the API, then the web service. It signs in with Workload Identity Federation, so no service account key exists, and it stays switched off until the repository variable `DEPLOY_ENABLED` is `true`.

Behind proxies the socket peer is the proxy, and the leftmost `X-Forwarded-For` entry is whatever the client wrote. `RIDEDESK_TRUSTED_PROXY_HOPS` says how many proxies append to that header, and the client address is read that many entries from the right (`backend/ridedesk/client_ip.py`); the login throttle and the public widget limits use it. The default, `0`, uses the socket peer, as in local development. nginx sends a shared secret (`RIDEDESK_PROXY_SECRET`) in `X-RideDesk-Proxy`, and only requests carrying it are read with every hop; a direct call to the API is read with one, so it cannot pass off an address it wrote. `RIDEDESK_OWNER_ORIGINS` lists the dashboard's public origin, because behind the proxy the API sees its own Host rather than the browser's.

## License

RideDesk is source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE). You may read, run, change and share it for any noncommercial purpose, including personal study, evaluation and use by noncommercial organizations. Commercial use, such as running it for a business or offering it to clients, needs a separate license from MalTar Designs.
