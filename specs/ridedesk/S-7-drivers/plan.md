# S-7 plan: Drivers and driver assignment

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** PR #8 (https://github.com/MalTarDesigns/ridedesk/pull/8) open against `feat/s-6-booking-form`, rebased onto its final head (`988ff41`), review changes done.
**Done:** Tasks 1 to 10. Backend: ruff, ruff format, mypy strict, pytest 535 passed, 10 skipped (64 of them S-7's). Frontend: lint, format check, 127 unit tests (40 of them S-7's), build, Playwright 5 passed at 375px (`tmp/s7-*.png`). Migration up, down and up again on top of `s6_phone_bookings`.
**Next:** The maintainer confirms the S-11.AC-3 decision below, then merge after S-6.
**Blockers:** None.
**Notes:** The migration `s7_drivers` follows `s6_phone_bookings`, one head.

Changes while building:
- Editing a driver is a `PUT` of the whole driver, not a `PATCH`: the form always has every field, and it avoids telling "left out" from "set to null".
- The window rule compares in UTC. A test written in New York time caught that Python adds and compares two times in the same zone by wall clock, which made the window 25 hours across the November clock change.
- S-11.AC-3 is wired here, after the rebase onto S-6 (which carries the S-11 core): an owner action rather than a stored toggle, see Approach 6.
- The base's detail screen and its booking-form e2e test look for "the" status line; the driver section adds live regions, so they now pick the booked notice by its text.
- The Material button behind `#addButton` is a component, so focus code reads its `ElementRef` explicitly. Playwright surfaced the console error; a unit test now checks where focus goes.

Decision for the maintainer to confirm at review (S-11.AC-3): the backlog asks for "a per-booking toggle" that sends ride details to the driver. This PR builds one-off send buttons on the booking detail ("Send by text", "Send by email") instead of a stored toggle. Sending is a moment (after assigning, or again when the ride changes), and a stored toggle would need its own rules for when it fires and whether a change re-sends. The screen shows when the details last went out and asks before sending again. If a stored toggle is still wanted, it is a `notify_driver` column plus a send on assignment, on top of the same endpoint.

Review changes (PR #8, first review):
- Rebased onto the final S-6 (`988ff41`, on S-11 `e006f6b`). Tests build settings with `suite_settings`; the send functions store messages in their own session, so the endpoint commits nothing extra; `BookingOut` carries `currency`.
- A deactivated driver's upcoming live rides count as needing a driver (badge and Unassigned filter). Saving a driver answers `upcoming_rides`, and Settings warns with a link to the Unassigned list.
- `/driver/details` answers 409 for no driver ("Assign a driver first"), a deactivated driver ("Reassign this ride first"), and a ride that is past, declined or cancelled ("This ride is not coming up").
- The details answer has a fixed sentence per cause (no contact, channel turned off, could not be sent); a provider's raw error stays in `messages.error`. New test: the SMS adapter raises, the answer is `sent: false` and a failed row is stored. New test: a send from `Origin: https://evil.example` is 403.
- The `driver_assignment` template names the drop-off, with a render test.
- The driver phone is checked on both sides against `^\+?[0-9(][0-9 ().-]{6,24}$` (the suggested pattern, plus a leading parenthesis so "(212) 555-0101" passes). Email is kept to `MAX_EMAIL` (254) on both sides.
- The Unassigned filter keeps to live statuses (`LIVE`, shared with the warning rule).
- The detail screen shows "Last sent <time> by text/email" from the messages list, and asks before sending again.
- The assign answer is dropped if the screen has moved to another booking, and the toggles show that booking's own driver.
- The driver row is locked while assigning (`with_for_update=True`), and bookings have an index on `(driver_id, business_id)`.
- The Unassigned toggle shows Material's check mark, so the choice is not shown by color alone. The router unit test is named for what it checks.

Decided now, built later:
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

**6. Sending the driver the ride details (S-11.AC-3).** `POST /v1/businesses/{id}/bookings/{booking_id}/driver/details` with `{"channel": "sms" | "email"}` builds a `DriverContact` from the `drivers` row and calls S-11's `send_driver_details`. Trade-off: an owner action, not a stored per-booking toggle, because sending is a moment (after assigning, or again when the ride changes) and a column would need its own rules for when it fires. The answer is `{sent, problem}` with status 200: a `MessageError` (no contact on that channel, the channel turned off) or a failed send is reported, never raised, so nothing about the booking fails. 409 when the ride has no driver. The detail screen shows "Send by text" and "Send by email" under the assigned driver, only for the contacts he has, and the outcome in a status line.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/models/driver.py`, `migrations/versions/s7_create_drivers.py` | `drivers`, and the bookings foreign key |
| `backend/ridedesk/drivers.py` | `needs_driver`, the warning window rule |
| `backend/ridedesk/api/v1/drivers.py` | Driver CRUD, assignment, and sending the driver the ride details |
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
9. After the rebase onto S-6: send the ride details endpoint and the detail screen action, with API and component tests, and the e2e test sending by text. Verify: pytest, `npm test`, Playwright.
10. Review changes (listed under Status), each test-first. Verify: every check green, CI green.

## Verify

- Locally: ruff, ruff format, mypy strict, pytest, and the frontend lint, format check, unit tests, build and Playwright all green.
- 375px screenshots of the driver list, the detail with assignment, and the list with the filter and badge (`tmp/s7-*.png`).
