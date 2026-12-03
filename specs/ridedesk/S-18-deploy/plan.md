# S-18 plan: Production deploy

## Status

**State:** in progress (deploy-ready, stopped before anything is created)
**Updated:** 2026-12-03
**Now:** PR #19 open against `feat/s-17-evals` (https://github.com/MalTarDesigns/ridedesk/pull/19), review changes pushed (see Review changes), waiting on the owner.
**Done:** Tasks 1 to 6, then the deferred work once S-5 to S-17 were in the base:
- `frontend/Dockerfile.prod` and `frontend/nginx/`: Node 24 build of the dashboard and widget, nginx-unprivileged on `$PORT`, SPA fallback, `/v1/` proxied to the API (not served by nginx), the widget at `/ridedesk-widget.js` with `Access-Control-Allow-Origin: *` and a 5 minute cache, security headers with a CSP. The dashboard's production build turns off critical CSS inlining, whose inline script the CSP would block.
- A `web` job in `deploy.yml` after the API, and CI checks for the web image (non-root, headers, fallback, proxy, 404 on a missing build file).
- Client IP behind proxies: `RIDEDESK_TRUSTED_PROXY_HOPS` and `client_address()` (`backend/ridedesk/client_ip.py`), used by the login throttle and the public widget limits (S-10), with tests that spoofed entries are ignored. uvicorn's proxy headers are off in the image, because with every proxy trusted it took the leftmost, client-written entry.
- `RIDEDESK_OWNER_ORIGINS`: the dashboard's public origin passes the owner same-origin check (`is_same_origin`) behind the proxy, with tests.
- The release command in the migration job: `alembic upgrade head`, then `check-configs`; a failing config stops the deploy. CI runs the same command and starts the API in production mode (email and SMS `disabled`, a throwaway job secret).
- `Dockerfile.prod` installs with `uv sync --frozen --no-dev`.
- `docs/deploy.md`: every setting from S-5 to S-17 with its production value (job secret at least 32 characters, one Stripe account), the web service, how requests flow, the hop check, business and owner creation, the Stripe webhook (four events, pinned API version, Stripe IP allowlist at Cloudflare), the reminder job every 15 minutes, and a go-live checklist (rate limits, cache rules that keep `no-store`, Turnstile, Maps key, evals, AI call retention, S-19 blocked on the client's site details).
- Checks: hadolint (both Dockerfiles) and actionlint clean; backend ruff, ruff format, mypy and pytest green; frontend lint, format, unit tests and both builds green.
**Next:** Owner approves the database host (`docs/decisions/database-host.md`), then creates the GCP project and works through `docs/deploy.md`.
**Blockers:** Owner decision. Nothing paid is created and no `gcloud` or `neonctl` command that creates or changes a resource runs in this story until the owner approves it (S-18.AC-1).
**Notes:** Placeholders only in docs (Example Car Service, `VERIFIED_DOMAIN`, `app.<domain>`), since the repo is public.

Decided now, built later:
- Restricting API ingress so direct `run.app` calls cannot spoof the client address: a follow-up (`docs/deploy.md`, How requests flow).
- Turnstile on the widget and AI call retention: follow-ups listed in the go-live checklist.
- Owner login throttling (S-5) counts failures per process, so the API runs with `--max-instances=1` in v1 until the counts move to the database.
- AC-3 (live health and login proof) and AC-5 (scheduler has called the endpoint once) need a live deploy, so they close after the owner approves.

## Review changes

From the review of PR #19 (2 high, 3 medium, plus smaller points):

- **Rollback** runs `--args="-c,alembic downgrade -1"`, since the job's command is `sh`.
- **Web identity:** the web service runs as `ridedesk-web`, which has no roles beyond reading the proxy secret; the deploy account has `serviceAccountUser` on it, and `deploy.yml` deploys with `--service-account`.
- **Direct calls cannot spoof the client address:** nginx sends `X-RideDesk-Proxy` with a shared secret from Secret Manager; `client_address` trusts every configured hop only when it matches (constant-time), otherwise one hop. Production refuses more than one hop without a secret of at least 32 characters, and an empty secret counts as none. The remaining gap (direct calls to the web service skipping Cloudflare) is documented with two fixes. The Maps daily quota is now a go-live blocker.
- **Health check before traffic:** both services deploy with `--no-traffic --tag candidate`, the tagged URL is checked, then `update-traffic --to-latest`.
- **Branch lock:** the environment is created with `deployment_branch_policy` and a `main` policy; the WIF condition also checks `assertion.ref == 'refs/heads/main'` and the owner's numeric id (`attribute.repository_owner_id`).
- **Neon floor:** the 15-minute reminder job keeps compute awake at least 8 hours a day (about 61 CU-hours a month): about $6.45 on Launch, about 61 of Free's 100 CU-hours. In both docs.
- **Secrets:** 9 (the app's 8 plus the proxy secret), about $0.18 a month; rotate by adding a version, redeploying, then destroying the old one (disabled versions still bill); rotating the job secret updates the scheduler header.
- **nginx:** `proxy_ssl_verify on` with the CA bundle and depth 3, a resolver from the container's DNS with a variable upstream, `location ^~ /v1/`, and a start-up check that refuses to run without `API_UPSTREAM` or `PROXY_SECRET`.
- **Supply chain:** base images pinned by digest; Dependabot for Docker and GitHub Actions; `persist-credentials: false` on checkout in `deploy.yml`.
- **Owner origins** are normalized (lowercase scheme and host, no trailing slash, no path), and the docs name both `run.app` URL formats.
- **Scheduler OIDC** noted as a follow-up.
- **Neon Free restore** corrected to Neon's wording: no charge, up to 6 hours, limited to 1 GB of change history.
- **Hop values** stated as unverified from documentation; the step 12 check is mandatory.

## Approach

**1. Database host: a decision, not a resource.** `docs/decisions/database-host.md` compares the smallest Cloud SQL for PostgreSQL 16 instance with Neon (Free and Launch), using prices read from the official pricing pages on 2026-12-03, with links, including the floor the reminder job sets. Its status stays "awaiting owner approval" until the owner signs off.

**2. API image.** `backend/Dockerfile.prod`, multi-stage, base images pinned by digest:

- Build stage: `python:3.12-slim` plus `uv`, `uv sync --frozen --no-dev --no-install-project` into `/opt/venv`, bytecode compiled.
- Runtime stage: the venv and only what runs in production (`ridedesk/`, `migrations/`, `verticals/`, `alembic.ini`). Non-root (uid 10001), files owned by root.
- `RIDEDESK_ENV=production` baked in, so the production settings check cannot fail open.
- `uvicorn --factory ridedesk.main:create_app` on `$PORT` with `--no-proxy-headers`: the app reads the client address itself (`ridedesk/client_ip.py`).

**3. Release job.** The same image runs `sh -c "alembic upgrade head && python -m ridedesk.cli check-configs"` as the Cloud Run job `ridedesk-migrate`. A failing migration or config stops the deploy before the API takes traffic. Migrations stay backward compatible with the running revision. With Neon the job uses the direct connection string.

**4. Deploy workflow.** `.github/workflows/deploy.yml`, on push to `main` and manual dispatch, switched off until the repository variable `DEPLOY_ENABLED` is `true`:

- Workload Identity Federation, no keys; the provider accepts only this repository, this owner id and `refs/heads/main`, and the deploy account only the `production` environment.
- `backend` job: build and push, run the release job, deploy with `--no-traffic --tag candidate`, check `/v1/health` on the tagged URL, then `update-traffic --to-latest`.
- `web` job, after it: the same for `frontend/Dockerfile.prod`, running as `ridedesk-web`, checking `/` and `/v1/health` through the proxy.
- Checkout without persisted credentials. No GitHub secrets: app secrets live in Secret Manager and are attached to the services once, by hand.

**5. Web image.** `frontend/Dockerfile.prod`: Node 24 build of the dashboard and the widget, then `nginxinc/nginx-unprivileged` (uid 101) on `$PORT`. nginx (`frontend/nginx/`): SPA fallback with `no-cache` on `index.html`, a year's cache on hashed files, the widget at `/ridedesk-widget.js` with `Access-Control-Allow-Origin: *` and a five-minute cache, a CSP and other security headers, and `location ^~ /v1/` proxied to the API with certificate verification, re-resolution and the proxy secret header. The dashboard's production build turns off critical CSS inlining, whose inline script the CSP would block. Chosen over Cloud Storage plus Cloud CDN, which needs a paid load balancer (about $18 a month).

**6. Client address and owner origins.** `RIDEDESK_TRUSTED_PROXY_HOPS`, `RIDEDESK_PROXY_SECRET` and `client_address()` give the login throttle and the public widget limits the real client; `RIDEDESK_OWNER_ORIGINS` (normalized) lets the dashboard's public origin pass the owner same-origin check behind the proxy.

**7. Deploy guide.** `docs/deploy.md`: every step from an empty project to a live deploy with each paid step marked and cited, every production setting, how requests flow and the mandatory hop check, business and owner creation, the custom domain, Stripe webhook and allowlist, the reminder job, rollback, and a go-live checklist.

**8. CI proves the images on every PR.** The `prod-image` job lints both Dockerfiles, builds both images, checks non-root users and the CA bundle, runs the release command and starts the API in production mode, checks the web image refuses to start without its settings, and checks the dashboard, the widget headers, the proxy and a 404 for a missing build file.

## Files

| Path | What |
|---|---|
| `docs/decisions/database-host.md` | Cloud SQL vs Neon, with cited prices and a recommendation |
| `docs/deploy.md` | Empty project to live deploy, and the go-live checklist |
| `backend/Dockerfile.prod`, `backend/.dockerignore` | API image |
| `frontend/Dockerfile.prod`, `frontend/nginx/` | Web image and nginx config |
| `frontend/angular.json` | Critical CSS inlining off for the dashboard's production build |
| `backend/ridedesk/client_ip.py`, `settings.py`, `auth.py`, `api/public_routes.py`, `api/customers.py`, `api/v1/auth.py` | Client address, proxy secret, owner origins |
| `backend/tests/test_client_ip.py`, `test_settings.py`, `test_auth_api.py`, `test_public_limits.py` | Tests for the above |
| `.github/workflows/ci.yml`, `deploy.yml`, `.github/dependabot.yml` | Image checks, deploy, update PRs |
| `.env.example`, `README.md` | New settings, Deploy section |

## Tasks

1. Database host decision with cited prices. Verify: every number has a source link and the check date.
2. Both production images. Verify: hadolint clean; the `prod-image` CI job builds, checks and starts them.
3. Client address, proxy secret and owner origins, test first. Verify: the new tests fail before and pass after; full backend suite green.
4. `deploy.yml`. Verify: actionlint clean; skipped without `DEPLOY_ENABLED`.
5. `docs/deploy.md` and the README section. Verify: every setting has a row; every paid step is marked; every id the workflow reads is created in a step; gcloud flags checked against the reference and cited.
6. Frontend checks. Verify: lint, format, unit tests and both builds green.

## Verify

- Locally: hadolint, actionlint, backend and frontend checks green (no Docker here).
- On the PR: CI green, including the `prod-image` job.
- After owner approval and setup (not in this pass): the deploy run is green, the hop check in step 12 passes, `/v1/health` returns 200 on the live URL, the dashboard login works, and the scheduler job's first run shows a 200 in its logs.
