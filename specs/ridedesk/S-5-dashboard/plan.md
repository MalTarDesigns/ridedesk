# S-5 plan: Angular app, owner login and the bookings dashboard

## Status

**State:** done (PR open)
**Updated:** 2026-12-03
**Now:** PR #5 open against `feat/s-4-intake-parser`; review changes made (see below), waiting for re-review.
**Done:** Tasks 1 to 9. Owner auth (migration `0005`, after S-4's `0004`), the owner-only bookings list and detail, phone bookings and the intake parse endpoint behind the owner session (replacing the interim 403s from S-3 and S-4), the Angular dashboard (login, list, calendar, detail), unit tests, Playwright, Docker Compose and CI jobs, README.
**Next:** Review and merge after PR #4.
**Blockers:** None.
**Notes:** The UI library choice was made by the owner on 12/03/2026: Angular Material (M3), mobile first at 375px, every visual value from design tokens.

Decided now, built later:
- Login throttling is built now, but per process (see Review changes). S-18 must keep Cloud Run at one or few instances, or move the counts to the database, and read the client address from the trusted proxy's `X-Forwarded-For`.
- Password reset and changing the owner's email: S-9 (Settings).
- The Unassigned filter and the no-driver badge: S-7.
- Approve and decline actions on the detail screen: S-8.

## Approach

**1. Owner auth on the backend.** One owner account per business.

- `owners` table: `business_id` (tenant, unique, so a business has a single owner), `email` (unique, stored lower case), `password_hash`.
- `owner_sessions` table: `business_id`, `owner_id`, `token_hash`, `expires_at`. The browser holds a random token in an `HttpOnly`, `SameSite=Lax` cookie. Only its SHA-256 is stored, so a database leak gives no usable sessions.
- Passwords are hashed with the standard library's scrypt and a random salt per password, and compared in constant time. No new dependency.
- Trade-off: a server-side session in an `HttpOnly` cookie, rather than a JWT in `localStorage`. Scripts cannot read the cookie, so an XSS bug cannot steal the session, and logout really ends it because the row is deleted. The cost is a database read per request, which is nothing at this load. `SameSite=Lax` stops other sites sending the cookie on cross-site POSTs, and the API only accepts JSON bodies.
- Endpoints: `POST /v1/auth/login` (204 and the cookie, or 401 with one message whatever was wrong), `POST /v1/auth/logout` (204), `GET /v1/auth/me` (the owner's email and business).
- `OwnerDep` reads the cookie and returns the owner, or 401. Dashboard routes depend on it, and a route under `/v1/businesses/{id}` also checks that the id is the owner's business (404 otherwise, so other tenants' ids are not confirmed).
- `python -m ridedesk.cli create-owner` creates the account (password from a prompt, or `RIDEDESK_OWNER_PASSWORD`). `seed-demo` creates a demo business and owner for Docker Compose and the end-to-end test.

**2. Angular workspace in `frontend/`.** Latest stable Angular (22), standalone components, signals, built-in control flow, strict TypeScript, zoneless, OnPush everywhere.

- `core/`: `AuthService` (the owner as a signal), a functional `authGuard`, and a functional interceptor that sends the user to login on a 401.
- `bookings/`: `BookingsApi` (typed client for the S-3 booking shape), list, calendar and detail screens.
- The dev server proxies `/v1` to the backend, so the cookie is same-origin and no CORS setup is needed.
- Page state is one value (`loading`, `error` or `done`), so a screen can never show a spinner and an error together.

**3. Mobile first with design tokens.** `src/styles/_tokens.scss` defines every color, spacing step, radius, font size and shadow as `--rd-*` custom properties, and the Material M3 theme reads its system colors from them. Component styles use only tokens. Layout starts at 375px, and wider screens add `min-width` media queries. Touch targets are at least 44px.

**4. Screens.**

| Screen | What the owner sees |
|---|---|
| Login | Email and password, an error that does not say which one was wrong |
| Bookings list | Upcoming bookings by pickup time: customer, time, pickup, status, source, flags, total |
| Calendar | A month calendar with days that have bookings marked, and that day's bookings below |
| Booking detail | Every submitted field, the itemised quote, flags with reasons, status, source, driver (not assigned yet) and timestamps |

**5. Tests and CI.** Backend: pytest for hashing, login, logout, expiry, the 401 on every dashboard route and the cross-tenant 404. Frontend: Vitest unit tests through `ng test` with `HttpTestingController` for the API. Playwright logs in through the real backend and checks the list, at 375px. CI gains a `frontend` job (lint, unit tests, build) and an `e2e` job (Postgres, the backend, the dev server, Playwright). The compose smoke test also checks the frontend answers.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/models/owner.py`, `migrations/versions/0005_*.py` | `owners` and `owner_sessions` |
| `backend/ridedesk/auth.py` | Password hashing, sessions, `OwnerDep` |
| `backend/ridedesk/api/v1/auth.py` | Login, logout, me |
| `backend/ridedesk/api/v1/bookings.py` | List and detail, owner only (after the rebase onto S-3) |
| `backend/ridedesk/cli.py` | `create-owner`, `seed-demo` |
| `backend/tests/test_auth.py`, `test_auth_api.py`, `test_cli.py` | Tests |
| `frontend/` | Angular workspace, Dockerfile, Playwright tests |
| `docker-compose.yml`, `.github/workflows/ci.yml` | Frontend service, CI jobs |
| `README.md`, `.env.example` | UI library choice, frontend run and check commands, new variables |

## Tasks

1. Password hashing and session helpers, test first. Verify: `pytest tests/test_auth.py`.
2. `owners` and `owner_sessions` models and migration. Verify: `test_models_match_migrations` and the tenancy test pass, and the migration downgrades.
3. Login, logout and me endpoints, with the 401 tests, test first. Verify: `pytest tests/test_auth_api.py`.
4. `create-owner` and `seed-demo`. Verify: `pytest tests/test_cli.py`.
5. Angular workspace with Material, tokens, lint and unit tests. Verify: `npm run lint`, `npm test`, `npm run build`.
6. Login screen, auth service, guard and interceptor, with unit tests. Verify: `npm test`.
7. Bookings list, calendar and detail against the S-3 contract, with mocked HTTP. Verify: `npm test`, a 375px screenshot in `tmp/`.
8. Docker Compose frontend service, Playwright login-and-list test, CI jobs, README. Verify: Playwright green locally, CI green.
9. After the rebase onto S-3: the owner-only bookings list and detail endpoints with tests, the frontend wired to them, and Playwright against real bookings. Verify: pytest, Playwright.

## Verify

- Locally: ruff, ruff format, mypy strict, pytest, and the frontend lint, unit tests, build and Playwright all green.
- A 375px screenshot of the bookings list and the calendar (`tmp/s5-*.png`).
- On the PR: every CI job green.

## Review changes

From the review of PR #5 (no blockers), 12/03/2026:

1. Login throttling now, not S-18: at most 4 scrypt hashes at once (a `BoundedSemaphore`), and failed logins counted per email and per address, 10 in 15 minutes, then 429 with `Retry-After`. Per process, in memory: each instance counts on its own and a restart forgets, so S-18 must keep instances low or move the counts to the database. Tests: `test_login_throttle.py`, `test_at_most_four_scrypt_hashes_run_at_once`, `test_repeated_failures_for_an_email_are_throttled`, `test_failures_from_one_address_are_throttled_across_emails`, `test_a_successful_login_resets_the_count`.
2. `.env.example` documents `RIDEDESK_SESSION_COOKIE_SECURE=true` and a commented, scripts-only `RIDEDESK_OWNER_PASSWORD`.
3. README seed command takes no password on the command line; it relies on the prompt, or `-e RIDEDESK_OWNER_PASSWORD` with no value.
4. The list and calendar ask for `limit=500` (the API maximum) and say "Showing the first 500" when a result is full. Tests in `bookings-list.spec.ts` and `bookings-calendar.spec.ts`.
5. `create-owner` refuses an email that already owns a business, and a malformed email, with a clean message. Tests in `test_cli.py`.
6. Login ends the session the browser already holds before starting a new one. Test: `test_login_ends_the_session_the_browser_already_holds`.
7. `restore()` treats only a 401 as logged out; other failures go to a retry screen (`/unavailable`) instead of login. Tests in `auth.service.spec.ts`, `auth.guard.spec.ts`, `unavailable-page.spec.ts`.
8. The list's `start` and `end` are `AwareDatetime`; a naive time is 422. Test: `test_the_list_rejects_a_window_without_a_timezone`.
9. The settings comment, `.env.example` and README say Chrome and Firefox accept the Secure cookie on `http://localhost`, and Safari may not (`RIDEDESK_SESSION_COOKIE_SECURE=false` for local Safari).
10. Owner writes (login, logout, phone bookings, intake parse, unsafe owner routes) refuse a browser `Origin` from another host with 403; online bookings stay open to the widget. The dev proxy keeps the browser's `Host` so the dashboard passes. Regression tests pin that a phone booking or login sent as `text/plain` or with no `Content-Type` is 422 and saves nothing (FastAPI already enforced this). Tests in `test_auth_api.py`, `test_dashboard_api.py`, `test_intake_api.py`.
11. The 375px screenshots were re-taken after these changes and attached to the PR.
