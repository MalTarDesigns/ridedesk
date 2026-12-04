# Real adapters plan: database calendar and Google maps

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** Rebased onto S-5 (`9b6cc70`) and the review fixed (below). The owner opens the PR against `feat/s-5-dashboard`.
**Done:** Tasks 1 to 6, and the rebase onto S-5 (the migration now follows `0005`). Verify green after the rebase: ruff, ruff format, mypy strict, pytest 343 passed and 7 skipped (the live Google maps and Anthropic contracts, which need keys). Frontend lint, format, 47 unit tests and build pass, and the Playwright login and list test passes against a backend on the database calendar (`tmp/real-adapters-e2e.txt`). The calendar contract runs against `mock` and `database`. The database calendar booking test fails with the mock calendar (201 where 409 is expected), so it tests the real behaviour. The four maps degradation tests failed before the quoting change (`tmp/real-adapters-maps-degrade-red.txt`). Migration `real_adapters_ride_ends_at` backfills an existing booking to pickup plus one hour, requires the column, and round-trips to `0005` (`tmp/real-adapters-migration.txt`).
After review: the eight findings are fixed test first. Verify green: ruff, ruff format, mypy strict, pytest 355 passed and 7 skipped. Against the code before the fixes, the new tests give 18 failures and one collection error (`tmp/real-adapters-review-red.txt`). The tests that keep the key out of errors and logs passed before too: they guard, they found no leak.
**Next:** The owner opens the PR; merge after PR #5.
**Blockers:** None.
**Notes:** Found while preparing the deploy: no story built a real maps or calendar adapter, so production would have priced per mile with made-up distances (mock maps) and kept availability in memory (mock calendar, lost on restart).

Decided now, built later:
- Two confirmations of overlapping bookings at the same moment could both pass the calendar check. Confirming is an owner action (S-6 phone bookings, S-8 approval), so S-8 takes a per-business lock (for example `pg_advisory_xact_lock`) around check and confirm. The database calendar checks in its own session, so it sees committed bookings only, never the caller's uncommitted changes: the lock must be held from the check until the confirming transaction commits.
- An external calendar (Google Calendar) is not needed in v1. When one is, it implements the same `CalendarProvider` and keeps the event id on the booking.
- A production guard that refuses `mock` maps stays with S-11 and S-18, as S-2 decided.

## Approach

**1. A `database` calendar provider.** Availability comes from the bookings table, so no external calendar is needed in v1.

- A slot is busy when a booking of the same business, in a status that holds the calendar, overlaps the ride window `[start, end)`. The set lives in one place, `HOLDS_CALENDAR` in `ridedesk/models/booking.py`: today only `confirmed`. A `requested` booking never holds time (S-3), and `declined` or `cancelled` release it. A later status that still means "the ride is on" (in progress, say) joins the set.
- A booking needs its end time to overlap anything, so migration `real_adapters_ride_ends_at` adds `bookings.ride_ends_at`: the end of the ride window S-3 already computes (the longest of the route time, the billed hours and one hour). Existing rows get `pickup_at + 1 hour`, the S-3 minimum.
- The calendar id stays the business id (`availability.calendar_id`), so the provider reads `business_id = UUID(calendar_id)`.
- The provider has its own small pool (`pool_size=2`, `pool_pre_ping`, a 3 second connect timeout) from `RIDEDESK_DATABASE_URL`. `Adapters.close()` disposes it when the app shuts down. Each check runs in its own short session, so it sees committed data only.
- An index over the holds, `ix_bookings_calendar_holds` on `(business_id, ride_ends_at) WHERE status IN ('confirmed')`, keeps the check to the business's current holds. The migration writes the statuses out, and a test fails if they drift from `HOLDS_CALENDAR`.
- `add_event` and `remove_event` have nothing to store: the booking's status is the hold, and `add_event` returns "". The `CalendarProvider` docstring says so: blocking time that has no booking (an owner's day off) is not supported by this provider. A caller that adds an event on confirm (S-8) still works with either provider.
- `availability.hold_window(booking, window)` sets `pickup_at` and `ride_ends_at` from the window just checked. It is the one place that writes a booking's hold.
- `RIDEDESK_CALENDAR_PROVIDER` defaults to `database`. Tests that hold time with `add_event` keep `mock` explicitly.

**Interface change (other branches must follow).** `CalendarProvider` itself is unchanged. What changes:

- The calendar contract no longer creates busy time with `add_event`. Each provider supplies a `hold` (busy a time, then release it): `add_event` and `remove_event` for the mock, a confirmed booking that is then cancelled for the database. Calendar ids in the contract are business ids (UUID strings).
- Contract providers are built with `Settings` pointed at the test database, so a provider that keeps data there can run.
- `Booking.ride_ends_at` is required. Any code that creates or confirms a booking, or changes its `pickup_at` (S-6 phone bookings, S-8 approval and edits), checks availability for the new `ride_window(...)` and then calls `hold_window(booking, window)`, so `pickup_at` and `ride_ends_at` always match the window that was checked. A hold whose window was never checked, or a moved pickup that keeps the old end, would block the wrong time.
- The default calendar provider is `database`. A test that holds time with `adapters.calendar.add_event` must build its app with `calendar_provider="mock"` (the `api` fixture does).

**2. A Google maps provider.** `GoogleMaps` calls the Routes API `computeRoutes` method, chosen with `RIDEDESK_MAPS_PROVIDER=google` and keyed by `RIDEDESK_GOOGLE_MAPS_API_KEY`.

From the Routes API docs (checked 2026-12-03):
- Request: `POST https://routes.googleapis.com/directions/v2:computeRoutes`, with headers `X-Goog-Api-Key` and `X-Goog-FieldMask` ([Get a route](https://developers.google.com/maps/documentation/routes/compute_route_directions)).
- The field mask is required ("This method requires that you specify a response field mask in the input", [computeRoutes reference](https://developers.google.com/maps/documentation/routes/reference/rest/v2/TopLevel/computeRoutes)). We ask for `routes.distanceMeters,routes.duration` only.
- Body: `origin` and `destination` as `{"address": ...}` (a Waypoint `address` is a "Human readable address or a plus code", [Waypoint](https://developers.google.com/maps/documentation/routes/reference/rest/v2/Waypoint)), `travelMode: DRIVE`, `routingPreference: TRAFFIC_UNAWARE` (the default, and the lowest latency, [RoutingPreference](https://developers.google.com/maps/documentation/routes/reference/rest/v2/RoutingPreference)). A price should not change with the traffic at quote time.
- Response: `routes[]` with `distanceMeters` (a number) and `duration` (a string of seconds such as `"165s"`). "If the array is empty, then it means no route could be found."

Behaviour:
- `httpx` with `httpx.Timeout(10.0, connect=3.0)`: ten seconds for an answer, three to reach the host. Miles are meters / 1609.344, rounded to one decimal; minutes are rounded up.
- No route, an HTTP error, a timeout or an unreadable response raise `MapsError`, whose message says which. An HTTP error also carries its status on `MapsError.status`. A blank address is still a `ValueError`, as the contract requires. The key is never logged or put in a message.
- Without a key, the registry raises `ProviderNotConfiguredError`, so the app fails at startup and the live contract test skips.
- `httpx` moves from the dev group to the runtime dependencies.

**3. A maps failure degrades the quote.** In S-3 a maps error was not caught, so it became a 500. Now `quote_trip` catches `MapsError` and carries on without a route, the same way S-3 handles a trip it cannot price:

- A trip priced hourly or by airport flat rate is quoted as usual. It never had a per-mile line.
- A distance trip cannot be priced. Pricing names `distance` as missing when both addresses are present but no distance is known.
- So the booking is still saved, without a quote and with `missing_info: cannot quote without: distance`, and the quote endpoint answers 422 at `["body", "distance"]`, as for any other missing input. The customer sees "We could not work out the distance. You can still send your request." The upstream reason goes to the log only.
- The failure is logged at ERROR for 401, 403 and 429 (a key or quota someone has to fix) and at WARNING otherwise (no route, an outage, a timeout).
- The ride window falls back to the one hour minimum when the route time is unknown.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/adapters/calendar.py` | `DatabaseCalendar` |
| `backend/ridedesk/adapters/maps.py` | `MapsError`, `GoogleMaps` |
| `backend/ridedesk/adapters/registry.py` | `database` and `google` entries |
| `backend/ridedesk/settings.py` | Provider choices, `calendar_provider` default, `google_maps_api_key` |
| `backend/ridedesk/models/booking.py` | `HOLDS_CALENDAR`, `ride_ends_at` |
| `backend/migrations/versions/real_adapters_add_ride_ends_at.py` | The new column, backfilled, and the holds index |
| `backend/ridedesk/availability.py` | `hold_window` |
| `backend/ridedesk/api/v1/bookings.py` | Stores the held window through `hold_window` |
| `backend/ridedesk/api/v1/quotes.py` | The customer message for an unknown distance |
| `backend/ridedesk/main.py` | Closes the adapters on shutdown |
| `backend/ridedesk/quoting.py`, `pricing.py` | Degrade on `MapsError`, name `distance` |
| `backend/tests/contracts/` | Calendar `hold` per provider, settings with the test database |
| `backend/tests/test_database_calendar.py`, `test_google_maps.py` | Provider unit tests |
| `.env.example`, `README.md` | Placeholders and an "Adapters" section |

## Tasks

1. `ride_ends_at`, `HOLDS_CALENDAR` and the migration. Verify: `test_models_match_migrations` passes, the migration round-trips, and a new booking stores its window end.
2. `DatabaseCalendar` and the contract `hold` fixtures (test first). Verify: the calendar contract passes for `mock` and `database`; requested, declined and cancelled bookings do not hold time.
3. Default `database` calendar, with a booking API test where a confirmed booking gives a 409 and a requested one does not. Verify: that test fails with the mock calendar.
4. `GoogleMaps` with unit tests on `httpx.MockTransport`: request shape and headers, unit conversion, no route, HTTP error, timeout, unreadable body, missing key (test first). Verify: tests green with no key set; the live contract test skips.
5. Quoting degrades on `MapsError` (test first). Verify: quote 422 names `distance`, booking saved with `missing_info`, an hourly trip still quoted.
6. README and `.env.example`. Verify: all checks green.

## Verify

- ruff, ruff format, mypy strict and pytest green against the shared Postgres on localhost:54329.
- `alembic downgrade 0005` and `upgrade head` on a scratch database.
