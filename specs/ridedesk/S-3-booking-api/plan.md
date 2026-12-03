# S-3 plan: Pricing engine, availability, flags and the booking API

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** PR #3 is open, stacked on PR #2, and waiting for merge: https://github.com/MalTarDesigns/ridedesk/pull/3
**Done:** Tasks 1 to 8, and the changes from review below. Verify green: ruff, ruff format, mypy strict, pytest 189 passed (58 before S-3, 166 before review). Migration `0003` round-trips to `0002` and back (`tmp/s3-migration.txt`). Live smoke run: quotes, bookings, 422, 404 and the stored rows (`tmp/s3-smoke.txt`). With the calendar check and flag storage removed, four booking API tests fail, so they test the real behaviour.
**Next:** Merge PR #2, then PR #3. Then S-4.
**Blockers:** None.
**Notes:** Prices in `car_service.yaml` are still placeholders, so the pricing tests use their own small config and only one smoke test touches the vertical file. In that placeholder config a Sprinter has no JFK flat rate, so a Sprinter airport request without a drop-off is saved with `missing_info`.

Decided now, built later:
- `bookings.driver_id` is a nullable UUID column with no foreign key. S-7 creates `drivers` and adds the foreign key in its migration.
- A `requested` booking does not block the calendar. The slot is held when the booking is confirmed: phone bookings in S-6, approval in S-8.
- The booking endpoint refuses `source: phone` with a 403 for now. S-5 adds owner auth and lets the logged-in owner through.
- `first_response_at` and `approved_at` stay empty here. S-8 sets them on approve, edit or decline.
- The calendar id for a business is its business id until a real calendar adapter needs a stored id.
- The owner's price override (S-6) gets its own column then. S-3 stores the calculated quote only.

## Approach

**1. Pricing is pure functions.** `ridedesk/pricing.py` takes a `Trip` (vehicle class, local pickup time, miles, hours, airport) and the config's `Pricing` section, and returns a `Quote`: currency, itemised lines and a total. No I/O, no clock. One function per rule, so each rule has its own table-driven test:

| Rule | Applies when | Amount |
|---|---|---|
| Hourly | `hours` is given | rate for the vehicle class times `max(hours, minimum_hours)` |
| Airport flat rate | no hours, and a flat rate matches the airport and vehicle class | the flat amount, replacing base and mileage |
| Base fare and per mile | otherwise | base fare for the class, plus `per_mile` times miles |
| After-hours surcharge | the local pickup time is inside `after_hours` | percent of the fare |
| Gratuity | always (0% gives no line) | percent of the fare, not of the surcharge |

- Money is `Decimal`, rounded to cents with half-up rounding on each line, so the lines always add up to the total.
- The after-hours window may run past midnight, the same rule as opening hours: an end at or before the start ends the next day.
- When the inputs cannot price the trip (no drop-off for a distance trip, an unknown vehicle class), `PricingError` names what is missing.

**2. Quoting glue.** `ridedesk/quoting.py` turns request details into a `Trip`: it converts the pickup time to the business timezone (a time without an offset is read as local) and asks the maps adapter for the distance when there is a drop-off.

**3. Form validation.** `ridedesk/booking_form.py` checks submitted fields against the configured `form_fields`: unknown keys, required fields, and each type (number, datetime, email, select options, text). Every problem is reported by field key. The schema gains one rule: every vertical's form must have a `pickup_at` datetime field, because every booking needs a time.

The core reads the pricing inputs from fields with fixed keys (`vehicle_class`, `pickup`, `dropoff`, `pickup_at`, `passengers`, `hours`, `airport`). These keys match the concepts the pricing schema already has, so no vertical is named in code. `car_service.yaml` gains optional `hours` and `airport` fields so its forms can reach the hourly and airport rules.

**4. Availability.** `ridedesk/availability.py` works out the ride window (pickup time plus the route time, the booked hours, or one hour, whichever is longest) and asks the calendar adapter whether it is free. A taken slot returns 409.

**5. Flags.** `ridedesk/flags.py` is a pure evaluator. Thresholds come from config:

| Flag | Raised when |
|---|---|
| `large_group` | passengers at or above `flags.large_group_passengers` |
| `last_minute` | pickup is less than `flags.last_minute_hours` away |
| `long_distance` | the route is at or above `flags.long_distance_miles` |
| `after_hours` | the local pickup time is inside `pricing.after_hours` |
| `missing_info` | the trip could not be priced, with what is missing |

Each flag is stored with a short reason, so the S-8 inbox can show why.

**6. Data model.** Migration `0003` creates `bookings`: `business_id` (tenant), `source` (`online` or `phone`), `status` (`requested`, `confirmed`, `declined`, `cancelled`), `pickup_at`, `fields` (JSONB), `quote` (JSONB breakdown) and `quote_total` (numeric, for reports), `flags` (JSONB), a nullable `driver_id`, and `created_at`, `first_response_at`, `approved_at`. Check constraints hold `source` and `status` to their values.

**7. API.** Two endpoints under `/v1`, both scoped to a business:

- `POST /v1/businesses/{business_id}/quotes` returns the itemised quote (200), or 422 naming what is missing.
- `POST /v1/businesses/{business_id}/bookings` validates the fields (422 by field), rejects a pickup in the past (422), checks availability (409), prices the trip, evaluates the flags and saves the booking as `requested` (201). A booking that cannot be priced is still saved, with no quote and a `missing_info` flag, so a messy request still reaches the owner.

Unknown business ids return 404. Both appear in `/v1/docs` with request and response schemas.

**8. Versioning.** The README documents it: the major version is in the path, changes inside `v1` are additive only, and a breaking change ships as `/v2` beside `/v1`.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/pricing.py` | Pricing rules and `Quote` |
| `backend/ridedesk/quoting.py` | Request details to `Trip`, with the maps adapter |
| `backend/ridedesk/booking_form.py` | Field validation against `form_fields` |
| `backend/ridedesk/availability.py` | Ride window and calendar check |
| `backend/ridedesk/flags.py` | Rule-based flags |
| `backend/ridedesk/models/booking.py`, `migrations/versions/0003_*.py` | `bookings` table |
| `backend/ridedesk/api/deps.py`, `api/v1/quotes.py`, `api/v1/bookings.py` | Endpoints and shared dependencies |
| `backend/ridedesk/config/schema.py`, `verticals/car_service.yaml` | `pickup_at` rule, `hours` and `airport` fields |
| `backend/tests/test_pricing.py`, `test_flags.py`, `test_booking_form.py`, `test_availability.py`, `test_quotes_api.py`, `test_bookings_api.py` | Tests |
| `README.md` | API section with the versioning approach |

## Changes from review

- Phone bookings return 403 until owner auth exists (S-5), instead of being accepted from anyone. Test: `test_a_phone_booking_needs_the_owner`.
- The ride window is worked out in UTC, so it holds real hours on the nights the clocks change. Tests: `test_ride_window_holds_real_hours_across_dst` (fall back and spring forward, America/New_York).
- `local_time`: a naive pickup time the clocks skip (spring-forward gap) is a 422 on `pickup_at` from both endpoints. A time the clocks repeat (fall back) is read as the first one, `fold=0`, still on summer time; the owner confirms the exact time with the customer anyway. Tests: `tests/test_quoting.py`, plus `test_a_pickup_time_the_clocks_skip_is_rejected` in both API test files.
- Offset pickup times: booking tests send `...T04:30:00Z` and a UTC time two hours out, and check the stored `pickup_at`, the after-hours flag and the last-minute flag. Unit tests cover `local_time` with naive and offset inputs.
- With a drop-off but no pickup, pricing names `pickup` as missing (it used to name `dropoff`). `Trip` carries the two addresses for this.
- `vehicle_class` and `airport` use the same bounded, trimmed `Text` type as the addresses.
- An hourly ride holds its billed hours on the calendar, `max(hours, minimum_hours)`, through a shared `billed_hours` helper. Test: `test_an_hourly_ride_holds_the_billed_hours`.
- `bookings` has one composite index on `(business_id, pickup_at)` instead of two single-column ones. Migration `0003` was edited in place because it is unmerged; it still round-trips to `0002` and back (`tmp/s3-migration.txt`).
- The required `pickup_at` form-field rule would reject a stored override that replaces `form_fields` without it. Nothing is deployed, so no data migration is needed.

## Tasks

1. Pricing rules, test first, one table-driven test per rule. Verify: `pytest tests/test_pricing.py`.
2. Form validation and the `pickup_at` schema rule, test first. Verify: `pytest tests/test_booking_form.py tests/test_config_schema.py`.
3. Flags evaluator, test first. Verify: `pytest tests/test_flags.py`.
4. Availability window and calendar check. Verify: `pytest tests/test_availability.py`.
5. `Booking` model and migration `0003`. Verify: `test_models_match_migrations` and `test_every_model_table_carries_business_id` pass, and the migration downgrades cleanly.
6. Quote endpoint with API tests. Verify: `pytest tests/test_quotes_api.py`.
7. Booking endpoint with API tests (validation, 409, saved as `requested`, flags stored, source and timestamps), plus the OpenAPI test. Verify: `pytest tests/test_bookings_api.py`.
8. README API and versioning section, `car_service.yaml` fields. Verify: smoke quote against `car_service.yaml`.

## Verify

- Locally: ruff, ruff format, mypy strict and pytest all green.
- A smoke run against a live server: quotes, bookings, a 422 and a 404 (`tmp/s3-smoke.txt`). The 409 is proven by `test_a_taken_time_is_refused_through_the_calendar`, because a `requested` booking does not hold the calendar and the mock calendar has no HTTP way to add an event.
- On the PR: both CI jobs green.
