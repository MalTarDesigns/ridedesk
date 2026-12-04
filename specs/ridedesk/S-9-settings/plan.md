# S-9 plan: Settings page with validated overrides

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** Review fixed and rebased onto the final S-8 (`feat/s-8-inbox`, `5469105`). PR #10 is open against it: https://github.com/MalTarDesigns/ridedesk/pull/10
**Done:** Tasks 1 to 7, the rebase, and the review changes below. Backend: ruff, ruff format, mypy strict, pytest 668 passed, 10 skipped (the real-adapter contract suites without keys). Frontend: lint, format, 177 unit tests, build. Playwright: all 10 specs pass at 375px against a seeded backend, 3 of them S-9. `check-configs` exits 0 on the seeded database. Red runs were kept for the settings API (19 failed before the implementation) and for each review fix. Migration upgrades from `s8_review`, downgrades and upgrades again.
**Next:** Review and merge after S-8.
**Blockers:** None.
**Notes:** Branches from S-5 (`77f82ce`) in the parallel wave with S-6, S-7, S-8 and S-10. S-7 adds `/settings/drivers` at the same time, so the route and the shell tab are added in small, separate edits that merge cleanly.

Review changes (PR #10):
- Prices are bounded and plain. `Money` takes a plain amount (`65`, `65.50`) below 100,000, with at most 2 decimal places, and rejects exponent text such as `1E+12`. Below 100,000 a price times hours or miles stays inside a booking's `Numeric(10, 2)` total for any real trip; an absurd distance at a huge per-mile rate could still overflow, which the quote path does not guard today.
- Save checks only the section on screen. The other sections are as loaded, and the API judges the whole config.
- A problem the form cannot put under a field is described in the owner's words ("Business hours, Friday closes: ..."), and one on another section's page links there.
- A save from a stale version is a 409 before any validation, so a stale tab is told to reload rather than to fix values that may have changed. The compare-and-swap in SQL still covers a save landing in between.
- A message subject must be one line, since a line break could add an email header.
- The out-of-bounds API tests assert exact error locations.
- `python -m ridedesk.cli check-configs` validates every business's merged config and names each failure. The README's Configuration section says to run it against production before deploying a stricter rule (the contact email check and the price bounds are the first).
- Leaving a section page with unsaved edits asks first (`canDeactivate`), in a unit test and in Playwright.

Decided now, built later:
- Checking the placeholders inside message templates (for example a misspelled `{customer_name}`): S-11, which renders them and knows the valid names.
- Password reset and changing the owner's email (deferred here from S-5): not in S-9.AC-1, which limits v1 Settings to four sections. Left for a later story once the owner asks for it.
- Adding or removing vehicle classes, payment methods or message types: not in v1. Settings edits the values of the ones the vertical defines.

## Approach

**1. Four sections, nothing else.** The owner edits only what S-9.AC-1 names:

| Section | Editable | Read only |
|---|---|---|
| `pricing` | Every price: base fare and hourly rate per vehicle class, minimum hours, per mile, airport flat rates, the after-hours window and surcharge, gratuity | Currency (a change is rejected) |
| `hours` | Which days are open, and the open and close times (the config's `profile.hours`) | |
| `payment_methods` | Each method's `handle` and `enabled` | Key, display name, kind, instructions |
| `templates` | Subject and body of each message type | The set of message types |

- The request body is a Pydantic model with `extra="forbid"`, so any other section or field (`flags`, a payment method's `display_name`) is a 422 at its path.
- Unknown keys are rejected at their path: a payment method or message type the business does not have, or the same payment method twice.
- A save lists exactly the business's payment method keys. Payment records (S-12) refer to methods by key, so a renamed key is rejected as unknown and a left-out one as missing.
- Message templates go through S-11's check on the merged config, so a template asking for an unknown variable is rejected at `templates.<type>.subject` or `.body`.
- Strings from the form are trimmed and bounded (handle 100, subject 200, body 5000 characters). An empty handle is stored as no handle.

**2. Endpoints, owner only.** `GET /v1/businesses/{id}/settings` and `PUT /v1/businesses/{id}/settings`, both behind `OwnedBusinessIdDep` (401 without a session, 404 for another tenant's id, as in S-5).

- `GET` returns the four sections from the resolved config, the vehicle class labels and the currency (for the form), and a `version`.
- `PUT` takes the four sections and the `version` the form was loaded with, and returns the saved settings with the new version.

**3. Validation reuses S-2's `save_overrides`.** The settings are written into the business's stored overrides, then `save_overrides` validates the merged config before it writes anything (S-9.AC-2). On failure nothing is stored and the response is a 422 in FastAPI's own shape (`loc`, `msg`), so the form reads one error format whether the problem was a bad type or a cross-section rule. `ConfigError` gains the structured `(path, message)` list it was formatting into strings, and config paths are mapped back to the request (`profile.hours.2.open` becomes `hours.2.open`).

**4. Optimistic concurrency with a version number.** `business_config_overrides` gains `version` (migration `s9_config_override_version`). No row means version 0.

- `save_overrides(..., expected_version=n)` writes only if the stored version is still `n`, in one statement: an `UPDATE ... WHERE version = n` (or an insert that does nothing on conflict when `n` is 0). No rows written means another tab saved first, so it raises `StaleConfigError` and the API answers 409. Nothing is overwritten silently.
- Without `expected_version` (seeding, tests) it saves unconditionally and still bumps the version.
- `GET` reads the version and the overrides from the same row, so a form can never pair an old config with a newer version.
- Trade-off: a version column rather than an ETag over the config. A counter is cheap to compare in SQL and easy to show in a test; an ETag would need hashing the merged config and an `If-Match` header the form has to carry. The version goes in the JSON body for the same reason.

**5. Whole-list replacement, decided.** S-2 merges mappings by key and replaces lists whole. Payment methods and opening hours are lists, so a save stores the full list: the current methods with the owner's handle and enabled values applied, and every open day. Templates are stored in full too, for the same rule. Effect: once the owner saves Settings, these four sections are his, and later changes to the vertical's defaults for them no longer reach his business. Every other section still follows the vertical. Overrides outside the four sections are kept as they are.

**6. The contact email format check (deferred from S-2).** `profile.contact.email` becomes Pydantic's `EmailStr`, which adds `email-validator`. Contact details are not editable in v1, but every config, including the vertical file, is now checked.

**7. Settings pages under `/settings`, one per section.** S-7 adds a Settings shell (a link per section, the open section below) with `/settings/drivers`. S-9 adds four more sections to it: `/settings/prices`, `/settings/payments`, `/settings/hours` and `/settings/messages`. One long page with every section ran to about 5,700px at 375px wide, too long to use on a phone.

- One component, `SettingsPage`, with a `section` input from the route's data. The API saves all four sections together under one version, so the form always holds all four and shows the one the route names. A problem the API reports in another section is listed in the summary, since its field is not on screen.
- `SETTINGS_SECTIONS` (`settings-sections.ts`) lists the four for the routes and the shell's links, apart from the page so it stays lazy loaded.
- Typed reactive forms. Money is kept as text with a decimal keypad and sent as strings, so no float rounding.
- Hours show all seven days, each with an Open toggle and two time fields. Closed days are left out of the saved list.
- The form checks only that a value is there and looks like a number. The backend owns every rule, and its field errors appear under the matching field (`mat-error`), with a summary at the top in an alert region. Focus moves to the first field with an error.
- On a 422 the form keeps the owner's edits so he can fix them; the saved config is unchanged. On a 409 the page says the settings were changed elsewhere and offers Reload. On success it says "Settings saved" in a status region and takes the new version.
- In S-7's Settings shell: the four sections are children of its `settings` route, `/settings` opens Prices, and the shell's links are `[...SETTINGS_SECTIONS, Drivers]`. Each section's heading is an `<h2>` under the shell's `<h1>Settings</h1>`. S-7's drivers spec now opens Drivers from the shell's links.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/owner_settings.py` | Settings models, `read_settings`, `save_settings`, path mapping |
| `backend/ridedesk/api/v1/settings.py` | `GET` and `PUT` endpoints |
| `backend/ridedesk/config/loader.py`, `errors.py` | Version-aware resolve and save, `StaleConfigError`, structured errors |
| `backend/ridedesk/config/schema.py` | `EmailStr` for the contact email |
| `backend/ridedesk/models/config_override.py`, `migrations/versions/s9_add_config_override_version.py` | `version` column |
| `backend/ridedesk/api/deps.py` | `unprocessable` accepts list indexes in a path |
| `backend/tests/test_settings_api.py`, `test_config_loader.py`, `test_config_schema.py` | Tests |
| `frontend/src/app/settings/` | `SettingsApi`, the form model, `SettingsPage`, `SETTINGS_SECTIONS`, unit tests |
| `frontend/src/app/app.routes.ts`, `shell/` | The `/settings` route and tab |
| `frontend/e2e/settings.spec.ts` | Playwright at 375px |
| `README.md` | The settings endpoints |

## Tasks

1. Version column, migration and the version-aware `save_overrides` with `StaleConfigError`, test first. Verify: `pytest tests/test_config_loader.py tests/test_migrations.py`.
2. Structured errors on `ConfigError`, and `EmailStr` for the contact email. Verify: `pytest tests/test_config_schema.py`.
3. `GET` and `PUT /settings`: owner only, allowed sections only, field errors, old config kept, 409 on a stale version, and a changed price changing the next quote (S-9.AC-3), test first. Verify: `pytest tests/test_settings_api.py`.
4. `SettingsApi` and the Settings page with the four sections, unit tests over mocked HTTP for load, save, field errors and the conflict. Verify: `npm test`.
5. Route and shell tab. Verify: `npm run lint`, `npm run build`.
6. Playwright: change a price and a handle and save, see a backend field error under its field, and reload to see the old value kept. Screenshots at 375px. Verify: `npm run e2e`, `tmp/s9-*.png`.
7. README API table, backlog status. Verify: every check in README "Checks" green.

## Verify

- Locally: ruff, ruff format, mypy strict, pytest, and the frontend lint, unit tests, build and Playwright all green.
- 375px screenshots of the Settings page and of a field error (`tmp/s9-*.png`).
