# S-7 plan: Drivers and driver assignment

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** Built and green on `feat/s-7-drivers`, branched from S-5 (`77f82ce`). Waiting for the rebase onto the final S-6 branch, then the PR.
**Done:** Tasks 1 to 8. Backend: ruff, ruff format, mypy strict, pytest 262 passed (36 new). Frontend: lint, format check, 61 unit tests (22 new), build, Playwright 2 passed at 375px (`tmp/s7-*.png`). Migration up, down and up again (`tmp/s7-migration-downgrade.txt`).
**Next:** Rebase onto the branch the coordinator names, then open the PR.
**Blockers:** None.
**Notes:** The migration is `s7_drivers` on top of `0004`. The coordinator re-points it into one line when the parallel stories are rebased.

Changes while building:
- Editing a driver is a `PUT` of the whole driver, not a `PATCH`: the form always has every field, and it avoids telling "left out" from "set to null".
- The window rule compares in UTC. A test written in New York time caught that Python adds and compares two times in the same zone by wall clock, which made the window 25 hours across the November clock change.
- The Material button behind `#addButton` is a component, so focus code reads its `ElementRef` explicitly. Playwright surfaced the console error; a unit test now checks where focus goes.

Decided now, built later:
- Sending the driver the `driver_assignment` message when he is assigned: S-11 (notifications).
- The rest of the Settings page (prices, payment handles, hours, wording): S-9, which extends the `/settings` shell added here.
- Showing the driver's name on the bookings list cards: not needed for the acceptance criteria, so the list shows only the warning badge.
- Blocking assignment on declined or cancelled rides: not needed yet. They never get the warning badge, and S-8 owns the status rules.

## Approach

**1. Drivers table.** `drivers`: `business_id` (tenant), `name`, `phone`, `email` (optional), `active`. A driver is never deleted, only deactivated, so past bookings keep pointing at him. A unique key on `(id, business_id)` lets `bookings` reference a driver together with its own `business_id`.

**2. The foreign key S-3 left out.** `bookings (driver_id, business_id)` references `drivers (id, business_id)`. Trade-off: a composite key, rather than `driver_id` alone, so the database itself refuses a driver from another business, not only the endpoint. With Postgres's default `MATCH SIMPLE` a null `driver_id` is not checked, so unassigned stays allowed.

**3. Endpoints, owner only.**

| Route | Does |
|---|---|
| `GET /v1/businesses/{id}/drivers` | All drivers, active first, then by name |
| `POST /v1/businesses/{id}/drivers` | Add one (name and phone required, email optional) |
| `PUT /v1/businesses/{id}/drivers/{driver_id}` | Edit, and deactivate or reactivate with `active` (the whole driver is sent, so there is no partial-update logic) |
| `PUT /v1/businesses/{id}/bookings/{booking_id}/driver` | `{"driver_id": ...}` assigns or changes the driver, `null` unassigns |

There is no delete route. Assigning an inactive driver, or one from another business, is a 422 on `driver_id`. The bookings list gains `?unassigned=true`.

**4. The warning window.** A new optional config section, `drivers.warning_hours` (default 24, also written in `car_service.yaml`). `BookingOut` gains `needs_driver`: true when the booking has no driver, is still live (requested or confirmed), and its pickup is after now and at most `warning_hours` later. The window is elapsed time, so across a daylight saving change "24 hours" is still 24 real hours, not the same clock time tomorrow. The rule is one pure function in `ridedesk/drivers.py`, computed by the API at request time, so the dashboard and any other client get the same answer without knowing the config or the clock.

**5. Dashboard.**

- Settings shell at `/settings`, with a section nav and a child outlet. S-9 adds its sections next to `drivers`. The main nav gains a Settings tab.
- `/settings/drivers`: the driver list (name, phone, email, active or not), an add form, edit in place, and deactivate or reactivate. Reactive forms with Material fields, mobile first.
- Booking detail: the Driver section lists the active drivers as a single-select toggle group. One tap assigns or changes the driver and saves at once; "Unassign" clears it. A link to Settings shows when there are no drivers yet.
- Bookings list: an All or Unassigned toggle, kept in the URL (`?unassigned=true`) so going back from a booking keeps the filter. Cards show a "Needs a driver" badge when `needs_driver` is true.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/models/driver.py`, `migrations/versions/s7_create_drivers.py` | `drivers`, and the bookings foreign key |
| `backend/ridedesk/drivers.py` | `needs_driver`, the warning window rule |
| `backend/ridedesk/api/v1/drivers.py` | Driver CRUD and assignment |
| `backend/ridedesk/api/v1/bookings.py` | `needs_driver` on `BookingOut`, `?unassigned=true` |
| `backend/ridedesk/config/schema.py`, `verticals/car_service.yaml` | `drivers.warning_hours` |
| `backend/tests/test_drivers.py`, `test_drivers_api.py` | Window rule and API tests |
| `frontend/src/app/drivers/` | Types, API client, the Settings driver list |
| `frontend/src/app/settings/` | The minimal Settings shell |
| `frontend/src/app/bookings/` | Assignment on the detail screen, the filter and the badge |

## Tasks

1. `needs_driver` with tests at both window edges, a past ride, a cancelled ride and a daylight saving change, test first. Verify: `pytest tests/test_drivers.py`.
2. `drivers.warning_hours` in the schema and `car_service.yaml`. Verify: the config tests pass, and the file still loads.
3. `drivers` model and migration with the composite foreign key. Verify: `test_models_match_migrations`, the tenancy test, a database test that refuses another business's driver, and the migration downgrades.
4. Driver CRUD endpoints, test first: 401 when not logged in, 404 across tenants, add, edit, deactivate. Verify: `pytest tests/test_drivers_api.py`.
5. Assignment endpoint, `needs_driver` on bookings and `?unassigned=true`, test first. Verify: pytest, including the window edges in the business timezone.
6. Settings shell and the driver list with unit tests. Verify: `npm test`.
7. One-tap assignment on the detail screen, the Unassigned filter and the badge, with unit tests. Verify: `npm test`.
8. Playwright: add a driver, assign him from the booking detail, see the badge go. 375px screenshots in `tmp/`. Verify: Playwright green, every check green.

## Verify

- Locally: ruff, ruff format, mypy strict, pytest, and the frontend lint, format check, unit tests, build and Playwright all green.
- 375px screenshots of the driver list, the detail with assignment, and the list with the filter and badge (`tmp/s7-*.png`).
