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

Pricing is plain code (`backend/ridedesk/pricing.py`, pure functions, `Decimal` money). AI never sets a price. A request that cannot be priced, for example one with no drop-off, is still saved, without a quote and with a `missing_info` flag, so the owner can follow up. Flags (`large_group`, `last_minute`, `long_distance`, `after_hours`, `missing_info`) take their thresholds from the business's config, and each is stored with a short reason.

A `pickup_at` with an offset keeps its instant; one without is read in the business's timezone. A local time the clocks skip (spring forward) is a 422 on `pickup_at`, and one they repeat (fall back) is read as the first of the two. Phone bookings (`source: phone`) are refused with a 403 until owner auth exists (S-5).

Validation errors are 422 responses in FastAPI's own shape, a list of `{loc, msg, type}`, with form problems at `["body", "fields", "<field key>"]`. The OpenAPI document is at `/v1/openapi.json`, browsable at `/v1/docs`.

### Versioning

- **The major version is in the path** (`/v1`). Clients such as the booking widget and other businesses' apps pin to it, and it is visible in every log line and support request.
- **Inside a version, changes are additive only:** new endpoints, new optional request fields, new response fields. Clients must ignore response fields they do not know. Renaming or removing a field, making an optional field required, or changing what a status code means is a breaking change.
- **A breaking change ships as `/v2`** beside `/v1`. Each version is its own router package (`backend/ridedesk/api/v1/`) over the same core, so the old version keeps working while clients move. `/v1` is retired only after its callers have moved, with a `Deprecation` header and a date announced first.
- Each version publishes its own OpenAPI document (`/v1/openapi.json`).
