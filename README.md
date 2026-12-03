# RideDesk

Booking and AI intake system for small service businesses. Angular, FastAPI, Postgres, Claude.

> Work in progress. The full README (pitch, architecture, design decisions, demo script) lands with the last story in [`specs/ridedesk/backlog.md`](specs/ridedesk/backlog.md).

## Run locally

With Docker:

```bash
docker compose up --build
curl http://localhost:8000/v1/health
```

The API docs are at <http://localhost:8000/v1/docs>.

Without Docker (needs Python 3.12, [uv](https://docs.astral.sh/uv/) and a Postgres 16 server):

```bash
cd backend
cp ../.env.example .env        # then point the URLs at your Postgres
uv sync
uv run alembic upgrade head
uv run uvicorn --factory ridedesk.main:create_app --reload
```

## Checks

```bash
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                  # needs RIDEDESK_TEST_DATABASE_URL, see .env.example
```

The test suite creates its own throwaway database on the server named by `RIDEDESK_TEST_DATABASE_URL`, migrates it, and drops it at the end.

## Configuration

Nothing about a particular business lives in code. Each business points at a **vertical**, a default config in `backend/verticals/<vertical>.yaml` (car service is the first). Its own changes are stored in the database and merged on top. The result is validated against one Pydantic schema (`backend/ridedesk/config/schema.py`), on load and before any change is saved. A bad value is reported by its path, for example `pricing.per_mile: Input should be a valid decimal`.

Every external service (maps, calendar, email, SMS, payments, the LLM) sits behind an interface in `backend/ridedesk/adapters/`, with a mock that needs no keys. `RIDEDESK_<SERVICE>_PROVIDER` picks the implementation, and every implementation must pass the same contract tests in `backend/tests/contracts/`.

## API

Every endpoint lives under a version prefix, and each business's resources sit under its id:

| Endpoint | Does |
|---|---|
| `POST /v1/businesses/{id}/quotes` | Prices a trip from the business's config: base fare and per mile (distance from the maps adapter), hourly with a minimum, airport flat rates, an after-hours surcharge and gratuity. Returns itemised lines and a total. Saves nothing. |
| `POST /v1/businesses/{id}/bookings` | Checks the fields against the business's configured form, checks the calendar (409 when the time is taken), prices the trip, computes rule-based flags and saves the booking as `requested`. |
| `POST /v1/businesses/{id}/intake/parse` | Reads free text ("Mr. Smith, JFK pickup Fri 9pm, 4 people plus golf bags") into the business's form fields, with a confidence for each, plus the required fields that are missing and the ones that need checking. Books nothing. See [AI intake](#ai-intake). |

Pricing is plain code (`backend/ridedesk/pricing.py`, pure functions, `Decimal` money). AI never sets a price. A request that cannot be priced, for example one with no drop-off, is still saved, without a quote and with a `missing_info` flag, so the owner can follow up. Flags (`large_group`, `last_minute`, `long_distance`, `after_hours`, `missing_info`) take their thresholds from the business's config, and each is stored with a short reason.

A `pickup_at` with an offset keeps its instant; one without is read in the business's timezone. A local time the clocks skip (spring forward) is a 422 on `pickup_at`, and one they repeat (fall back) is read as the first of the two. Phone bookings (`source: phone`) are refused with a 403 until owner auth exists (S-5).

Validation errors are 422 responses in FastAPI's own shape, a list of `{loc, msg, type}`, with form problems at `["body", "fields", "<field key>"]`. The OpenAPI document is at `/v1/openapi.json`, browsable at `/v1/docs`.

### Versioning

- **The major version is in the path** (`/v1`). Clients such as the booking widget and other businesses' apps pin to it, and it is visible in every log line and support request.
- **Inside a version, changes are additive only:** new endpoints, new optional request fields, new response fields. Clients must ignore response fields they do not know. Renaming or removing a field, making an optional field required, or changing what a status code means is a breaking change.
- **A breaking change ships as `/v2`** beside `/v1`. Each version is its own router package (`backend/ridedesk/api/v1/`) over the same core, so the old version keeps working while clients move. `/v1` is retired only after its callers have moved, with a `Deprecation` header and a date announced first.
- Each version publishes its own OpenAPI document (`/v1/openapi.json`).

## AI intake

Claude does one job in the booking flow so far: it reads a messy request into booking fields. Everything around that call is plain code (`backend/ridedesk/intake.py`).

- **Only the owner may call it.** Each parse is a paid model call, so the endpoint answers 403 until owner auth exists (S-5), like phone bookings.

- **The form is the schema.** The prompt lists the business's configured `form_fields`, and the model answers in one fixed shape (key, value, confidence). Code then checks each value against its field exactly as a submitted booking is checked. A value that does not fit, a value below 0.6 confidence, or a field the model calls ambiguous is listed in `unclear` for the owner to check. Keys that are not on the form are dropped.
- **AI never sets a price.** The prompt forbids it, and price is not a form field, so a price in the text cannot reach the booking.
- **Relative dates use the business's timezone.** The request carries the current local date and weekday from `businesses.timezone`, and the model's answer is read as local time in that zone.
- **The request text is data.** It is fenced in `<request>` tags, any such tag inside the text is escaped so it cannot end the fence, and the prompt tells the model to ignore instructions in it.
- **Failure is normal.** A reply that is not valid JSON, or does not fit the schema, is retried once. Nothing else is retried, and the SDK makes no retries of its own. After that, or after any other failure, the endpoint still answers 200 with `fallback: true`, no fields, and every required field listed as missing, so the owner fills in the form by hand.
- **Every call is logged** to `ai_calls`: the prompts, the raw reply, tokens, latency, cost in USD (from a per-model price table in `backend/ridedesk/ai_calls.py`) and a status (`ok`, `invalid_output`, `truncated`, `timeout`, `refused`, `config_error`, `bad_request`, `rate_limited`, `error`). A failed attempt is logged too, since it can still cost tokens, along with the HTTP status and API error type, and a warning goes to the server log. When no reply came back, tokens and cost are null rather than zero. The prompts and replies hold customer details, so every read of `ai_calls` is scoped to its business.

The mock LLM is the default, and every test uses it. To call Claude, set `RIDEDESK_LLM_PROVIDER=anthropic` and `RIDEDESK_ANTHROPIC_API_KEY`. `RIDEDESK_LLM_MODEL` picks the model (default `claude-sonnet-5-5`) and `RIDEDESK_LLM_TIMEOUT_SECONDS` bounds the wait (default 20).
