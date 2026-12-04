# S-10 plan: Embeddable booking widget

## Status

**State:** done
**Updated:** 2026-12-03
**Now:** PR #11 (https://github.com/MalTarDesigns/ridedesk/pull/11), rebased onto the final `feat/s-9-settings` (7e3c1f7) with the review changes below.
**Done:** Tasks 1 to 8, the rebase changes and the review changes below. Verify green: ruff, ruff format, mypy strict, pytest 733 passed (10 skipped live contract tests); frontend lint, format, unit tests (dashboard 177, widget 29), both builds; Playwright 14 passed (the widget booking and isolation tests at 375px and 1280px, plus every dashboard test). The widget is one file, `main.js`, 167 kB raw, 55 kB gzipped. Evidence: `tmp/s10-backend-checks.txt`, `tmp/s10-frontend-checks.txt`, `tmp/s10-e2e.txt`, `tmp/s10-*.png`.
**Next:** Merge after PR #10.
**Blockers:** None.
**Notes:** The hostile page caught a real leak on its first run: the tokens were in `rem`, so the page's `html { font-size: 24px }` scaled the whole widget by 1.5. The tokens mixin now takes a `$unit`; the dashboard keeps `rem` and the widget uses `em`, relative to the host's reset `medium` size, which still follows the visitor's browser font setting. The widget's breakpoint is a container query (`min-width`), because the widget's width is the column the website gives it, not the viewport. Runs in parallel with S-6 to S-9 and rebases once onto the branch the coordinator names before its PR. No migration: the allowed origins live in the business config, which already has per-business overrides.

Review changes (PR #11):
- Rebase onto the final S-9: the receipt is built right after the commit and before the session closes, and customers never get a `BookingCreated` built. `test_an_unusual_request_from_the_site_gets_a_receipt_and_still_its_draft`.
- Abuse controls, in-app (`ridedesk/rate_limit.py`, `api/customers.py`, `api/public_routes.py`): per address, 30 quotes a minute, 5 customer bookings in 10 minutes and 60 preflights a minute, each a 429 with `Retry-After`; at most `widget.daily_booking_limit` online requests per business a day (default 200, counted in the database); a 32 KB body cap on the public routes (413, or 411 without a length); a honeypot field that gets a made-up receipt and stores nothing; at most 20 AI drafts per business an hour, after which a request gets an `unavailable` suggestion. The owner on his own site is never limited. Tests: `tests/test_public_limits.py`.
- The in-memory limits are per process: right for v1's single instance (S-18 decides scaling). Go-live items for S-18: a Cloudflare rate-limit rule on the public routes, Turnstile on the form, and a Google Maps key restricted to the API with a daily quota and a budget alert. Behind a proxy the address is the proxy's until S-18 configures the trusted forwarded header.
- `Vary: Origin` on every response on the public routes, with or without an Origin, preflights included. An OPTIONS that is not a preflight passes through to the app.
- `RIDEDESK_CORS_DEV_ORIGINS` defaults to `[]`. `.env.example`, Docker Compose, the test settings and the CI end-to-end job set the local test pages.
- `branding.font_family` is at most 200 characters of letters, digits, spaces, commas, quotes and hyphens, so it cannot end the CSS declaration it is written into.
- The whole booking only for the business's owner, logged in and same-origin (the rule of `check_same_origin`); anyone else, the owner on another site and the owner of another business included, gets a receipt.
- Each business's allowed origins are cached for 60 seconds (`OriginCache`).
- Quoting treats a total that would not fit `Numeric(10, 2)` as unpriceable: a 422 at `total` with a customer-safe message from the quote endpoint, and a saved request without a quote and with `missing_info`.
- Widget: after a 422 focus moves to the first `aria-invalid` field, and the alert says "highlighted" only when a field is; otherwise it shows the API's messages. The quote hint asks to check a filled-in detail it rejected instead of to add it. A 429 shows the API's sentence. Two-tone focus ring (a text-colored outline over a surface-colored halo), `:host { direction: ltr; unicode-bidi: isolate }`, and the region is named by its heading only once the heading exists (`aria-label` before).
- README: the bundle name is left to S-18, and `api-url` must be `https`.

Changes at the rebase onto S-9:
- Customers get a receipt from `POST bookings`: `booking_number`, `status` and `estimate` (currency and total, or null when it could not be priced). The business's logged-in owner still gets the whole booking. Flags, their reasons, the breakdown and the stored fields never reach a customer. Tests: `test_a_customer_gets_a_receipt_without_internal_details`, `test_a_request_that_cannot_be_priced_has_no_estimate`, `test_the_owner_still_gets_the_full_booking_back`. Tests that act on a customer's request look its id up from the booking number (`Api.requested_id`).
- The widget shows the booking number on the confirmation, and shows the API's customer-safe message when the distance cannot be worked out (a 422 at `distance`) instead of a generic one.
- S-5's Origin check guards owner writes only. `test_an_allowed_site_can_book_while_owner_routes_refuse_it`: an allowed site books (201 with CORS headers) while a phone booking from it is refused (403).

Decided now, built later:
- Who hosts the bundle in production (the API, a CDN or the website itself): S-18 and S-19. The widget calls the API on the origin it was loaded from unless `api-url` says otherwise, so either works.
- The edge controls (Cloudflare rate limit, Turnstile, a restricted Maps key with a quota and budget alert), the trusted forwarded header, and a stable bundle name: S-18.
- Setting a business's allowed origins from the Settings page: not planned for v1. They are set once at onboarding as a config override.

## Approach

**1. Public config endpoint.** `GET /v1/businesses/{business_id}/public-config` returns only what the widget renders:

| Key | Holds |
|---|---|
| `name` | The business name |
| `branding` | Logo URL, primary and accent colors, font family |
| `form_fields` | Key, label, type, required, and select options as `{value, label}` |
| `quote_fields` | The form keys that feed the quote, so the widget can ask for an estimate without knowing the pricing inputs |

- The response is built from explicit Pydantic models, never by dumping the config, so a new config section cannot leak by accident.
- No prices, payment methods or handles, contact email, templates, agent instructions, flags or allowed origins. The widget takes no payment, so it needs no payment details at all. A test lists the exact keys and checks that none of the real config's private values appear anywhere in the body.
- Option labels: a `vehicle_class` select shows the vehicle class labels, a `trip_type` select the trip type labels. Any other option is its own label.

**2. CORS per business.** The business config gains a `widget` section with `allowed_origins` (scheme, host and optional port, no path). A small middleware handles the three public routes only: `GET public-config`, `POST quotes`, `POST bookings`.
- An allowed `Origin` gets `Access-Control-Allow-Origin` set to that origin and `Vary: Origin`. Preflights for an allowed origin and the route's method get 204 with the method and `Content-Type`. A preflight from any other origin gets 403 and no CORS headers.
- No `Access-Control-Allow-Credentials`, ever: the widget sends no cookies, and the owner's session cookie stays out of cross-origin requests.
- Dev default: `RIDEDESK_CORS_DEV_ORIGINS` (default `http://localhost:4300` and `http://127.0.0.1:4300`, the local test pages) is allowed for every business.
- Owner routes (`GET bookings`, the dashboard) get no CORS headers from any origin.

**3. Widget project.** A second project, `widget`, in the existing Angular workspace (`frontend/projects/widget`), built with the application builder and no index page into one ES module, `dist/widget/browser/main.js`. `main.ts` creates the application and registers the `ridedesk-booking-widget` custom element with `@angular/elements`.
- Inputs: `business-id` (required) and `api-url` (optional, defaults to the origin the script was loaded from).
- Plain semantic HTML controls instead of Angular Material. Material's select and datepicker open in an overlay on `document.body`, outside the Shadow DOM, where the host page's CSS reaches them, and the form fields would roughly double the bundle. Native `select` and `datetime-local` work inside the shadow root and on every phone.
- `fetch` instead of `HttpClient`: three calls, no interceptors, and a smaller bundle.
- Embed snippet: `<script type="module" src=".../main.js"></script>` and `<ridedesk-booking-widget business-id="..."></ridedesk-booking-widget>`.

**4. Form, quote and confirmation.**
- The config loads with `resource()`, so the screen is one of loading, error or ready.
- Each configured field renders by type with a visible label, `required`, the right input type and `autocomplete` hint. Server 422 problems show under their field with `aria-invalid` and `aria-describedby`.
- The quote is a second `resource()` keyed on the `quote_fields` values. Its loader waits 400 ms (aborted when the inputs change again), so typing does not send a request per key. The estimate sits in a polite live region and says that the owner confirms the final price. A 422 shows which details are still needed.
- Submit posts the booking. 201 shows "Request received" and moves focus to it. 409 says the time is taken. Anything else shows a retry message.

**5. Branding on the design tokens.** The widget's stylesheet includes the same `_tokens.scss` as the dashboard, applied on the widget's root element inside the shadow root instead of `:root`. The business's `primary_color`, `accent_color` and `font_family` are written onto `--rd-color-primary`, `--rd-color-accent` and `--rd-font-family` on that element. `--rd-color-on-primary` is black or white, whichever has the higher WCAG contrast with the primary color. `_tokens.scss` becomes a mixin so both apps include it; the dashboard still applies it on `:root`.

**6. Style isolation.** `ViewEncapsulation.ShadowDom` keeps the widget's styles in, and keeps the page's selectors out. Inherited properties (font, color, line height, letter spacing) still cross a shadow boundary, so `:host { all: initial !important }` resets them. Important declarations from inside a shadow tree beat the page's, even the page's `!important` rules on `*`.

**7. Test pages and Playwright.** `projects/widget/test-pages/plain.html` embeds the widget with one script tag. `hostile.html` does the same under aggressive global CSS (`*` rules with `!important`, restyled inputs, buttons and headings, odd fonts, a page-wide `--rd-color-primary`). A static server on port 4300 serves them, so the widget calls the API on port 8000 cross-origin and CORS is exercised for real.
- `e2e/widget.spec.ts` books end to end through the plain page: the form renders from the API, the estimate appears, submit shows "Request received", and the owner's API lists the booking.
- The hostile page test checks that the page's styles do not reach the widget (computed styles inside the shadow root match the plain page) and that the widget's styles do not reach the page (a page element next to it keeps its own styles). Screenshots at 375px and 1280px go to `tmp/`.

**8. Bundle size.** An `initial` budget on the widget build (warning 250 kB, error 400 kB) and a CI check that the build emits exactly one script. The raw and gzip sizes go in the README and the PR.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/config/schema.py`, `verticals/car_service.yaml` | `widget.allowed_origins` |
| `backend/ridedesk/api/v1/public_config.py` | Public config endpoint |
| `backend/ridedesk/api/cors.py`, `ridedesk/main.py` | Per-business CORS middleware |
| `backend/ridedesk/settings.py`, `.env.example` | `RIDEDESK_CORS_DEV_ORIGINS` |
| `backend/tests/test_public_config_api.py`, `test_widget_cors.py`, `test_config_schema.py` | Tests |
| `frontend/angular.json`, `package.json` | The `widget` project, scripts, `@angular/elements` |
| `frontend/projects/widget/` | The element, its API client, branding mapping, unit tests, test pages |
| `frontend/src/styles/_tokens.scss`, `src/styles.scss` | Tokens as a mixin, applied on `:root` by the dashboard |
| `frontend/e2e/widget.spec.ts`, `playwright.config.ts` | End-to-end and isolation tests, the static server |
| `.github/workflows/ci.yml` | Widget lint, tests, build, single-file check |
| `README.md` | Embed snippet, CORS setting, bundle size |

## Tasks

1. `widget.allowed_origins` in the schema, test first. Verify: `pytest tests/test_config_schema.py`.
2. Public config endpoint with the no-leak test, test first. Verify: `pytest tests/test_public_config_api.py`.
3. CORS middleware with tests for allowed, disallowed, dev default, preflight, owner routes and no credentials. Verify: `pytest tests/test_widget_cors.py`.
4. Tokens as a mixin; the dashboard looks the same. Verify: dashboard `npm test`, `npm run build`, Playwright login test.
5. Widget project, API client and branding mapping with unit tests. Verify: `ng test widget`.
6. The widget component: form, quote, submit, confirmation, errors, with unit tests. Verify: `ng test widget`, `ng build widget` emits one file.
7. Test pages, Playwright booking and hostile page tests, screenshots. Verify: `npm run e2e`, `tmp/s10-*.png`.
8. CI, README embed snippet and bundle size, backlog status. Verify: all checks green locally.

## Verify

- Backend: ruff, ruff format, mypy strict and pytest green.
- Frontend: lint, format check, unit tests (dashboard and widget), both builds, Playwright green.
- Screenshots of the plain and hostile pages at 375px and desktop (`tmp/s10-*.png`).
- Bundle size reported (raw and gzip).
