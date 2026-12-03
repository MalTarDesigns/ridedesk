# S-18 plan: Production deploy

## Status

**State:** in progress (deploy-ready, stopped before anything is created)
**Updated:** 2026-12-03
**Now:** Branch `feat/s-18-deploy` pushed, no PR yet. Waiting on the owner.
**Done:** Tasks 1 to 6. Database decision written (Neon recommended, awaiting approval). `backend/Dockerfile.prod`, the `prod-image` CI job, `deploy.yml` (skipped until `DEPLOY_ENABLED` is `true`), `docs/deploy.md` and a README Deploy section. Locally: hadolint and actionlint (with shellcheck) clean; the production file layout with a `--no-dev` venv migrated a fresh database and answered `/v1/health` 200 on `PORT=18080` (`tmp/s18-lint.txt`); ruff, ruff format, mypy strict and pytest (189 passed) green (`tmp/s18-checks.txt`).
**Next:** Owner approves the database host (`docs/decisions/database-host.md`), then creates the GCP project and works through `docs/deploy.md`.
**Blockers:** Owner decision. Nothing paid is created and no `gcloud` or `neonctl` command that creates or changes a resource runs in this story until the owner approves it (S-18.AC-1).
**Notes:** S-18 depends on S-10, S-13 and S-14, which are not built yet. This pass takes the story as far as it can go without a cloud account or money, so the rest is a checklist once those stories merge.

Decided now, built later:
- Frontend Dockerfile and the deploy job for it: after S-5 creates `frontend/` (see Approach 5). Guessing at the Angular paths now would only be rewritten.
- The widget's CORS headers and the API's CORS allowlist: S-10 (the widget) adds the setting, `docs/deploy.md` already has the step.
- The reminder endpoint, its path and its secret header name: S-14. The Cloud Scheduler step in `docs/deploy.md` takes them as placeholders.
- Stripe webhook URL and signing secret: S-13. The deploy guide has the step.
- The production guard is S-11's (it refuses `mock` email and SMS when `RIDEDESK_ENV=production`). This story bakes `RIDEDESK_ENV=production` into `Dockerfile.prod` so the guard cannot fail open, and `docs/deploy.md` step 7 lists the production value of every provider (maps `google` and calendar `database` from the real-adapters branch, email `resend`, SMS `disabled`).
- Owner login throttling (S-5) counts failures per process, so the API runs with `--max-instances=1` in v1 until the counts move to the database.
- AC-3 (live health and login proof) and AC-5 (scheduler has called the endpoint once) need a live deploy, so they close after the owner approves and S-5 and S-14 merge.

## Approach

**1. Database host: a decision, not a resource.** `docs/decisions/database-host.md` compares the smallest Cloud SQL for PostgreSQL 16 instance with Neon (Free and Launch), using prices read from the official pricing pages on 2026-12-03, with links. It covers cold starts, connections from Cloud Run, backups and restore, and recommends one. Its status stays "awaiting owner approval" until the owner signs off.

**2. Production backend image.** `backend/Dockerfile.prod`, multi-stage:

- Build stage: `python:3.12-slim` plus `uv` (same pinned uv as the dev image and CI), `uv sync --frozen --no-dev` into `/opt/venv`, bytecode compiled.
- Runtime stage: `python:3.12-slim`, the venv copied in, and only what runs in production copied from the source (`ridedesk/`, `migrations/`, `verticals/`, `alembic.ini`). No tests, no dev tools, no `.env`.
- Runs as a fixed non-root user (uid 10001). The app files stay owned by root, so the process cannot rewrite its own code.
- `uvicorn --factory ridedesk.main:create_app` on `0.0.0.0:$PORT`. Cloud Run sets `PORT`, and the image defaults it to 8080. `FORWARDED_ALLOW_IPS=*` so redirects keep `https` behind Cloud Run's front end, which is the only thing that can reach the container.
- The dev `backend/Dockerfile` stays as it is for Docker Compose (hot reload, migrations on start).

**3. Migrations as their own step.** The same image runs `alembic upgrade head` as a Cloud Run job (`ridedesk-migrate`). The deploy workflow points the job at the new image, executes it and waits, and only deploys the service if it succeeds. Migrations must stay backward compatible with the running revision (add first, remove in a later release), because the old revision serves traffic while they run. With Neon, the job uses the direct (unpooled) connection string, as Neon recommends for schema migrations.

**4. Deploy workflow.** `.github/workflows/deploy.yml`, on push to `main` and on manual dispatch:

- Switched off by default: the job runs only when the repository variable `DEPLOY_ENABLED` is `true`. Environment-scoped variables cannot be read in a job-level `if`, so the switch is a repository variable and everything else is in the `production` environment. Until the owner sets it, every merge shows the deploy as skipped, not failed.
- Authenticates with Workload Identity Federation (`google-github-actions/auth`, pinned by SHA). No JSON key exists anywhere. The pool only trusts this repository, and the deploy service account only trusts the `production` environment's tokens.
- Builds `backend/Dockerfile.prod`, tags it with the commit SHA, pushes to Artifact Registry, updates and runs the migration job, deploys the Cloud Run service, then calls `/v1/health` on the service URL and fails the run if it is not 200.
- Every id is a GitHub environment variable (`GCP_PROJECT_ID`, `GCP_REGION`, `GCP_WIF_PROVIDER`, `GCP_DEPLOY_SA`, `GCP_ARTIFACT_REPO`, `CLOUD_RUN_SERVICE`, `MIGRATE_JOB`). App secrets live in Secret Manager and are attached to the service once, by hand, so the workflow needs no GitHub secrets at all and never sees a secret value.
- The workflow only changes the image. Service settings (secrets, service account, database connection, scaling) are set once by the steps in `docs/deploy.md`, so a merge cannot change them by accident.

**5. Frontend deploy design (built after S-5).** Recommended: the Angular build served by nginx on its own Cloud Run service (`ridedesk-web`).

| Option | For | Against |
|---|---|---|
| nginx on Cloud Run (recommended) | Same pipeline, registry and auth as the API. Scales to zero inside the Cloud Run free tier. One image serves the dashboard and the widget bundle | No CDN in front, which is fine for one business's traffic |
| Cloud Storage plus Cloud CDN | Edge caching | Needs a global external Application Load Balancer for HTTPS and a custom domain, which is billed per forwarding rule hour (about $18 a month at the listed $0.025 an hour), a fixed cost bigger than the rest of the stack |

The follow-up `frontend/Dockerfile`: a Node build stage (`npm ci`, `ng build`), then `nginxinc/nginx-unprivileged` (non-root, listens on 8080) with the build output. nginx serves the dashboard with an `index.html` fallback for client-side routes, `no-cache` on `index.html` and long caching on hashed files. The widget bundle is served under `/widget/` with `Access-Control-Allow-Origin: *`, because an Angular Element bundle is an ES module and browsers fetch cross-origin module scripts in CORS mode. The API base URL is read at runtime from a small `config.json` that nginx renders from an env var at start, so one image works in every environment. Paths are confirmed against what S-5 and S-10 actually build.

**6. Deploy guide.** `docs/deploy.md` lists every step from an empty GCP project to a live deploy, with each step that costs money marked, and the console or CLI command for each: APIs, Artifact Registry, service accounts and Workload Identity Federation, Secret Manager entries for every variable in `.env.example`, the database (per the decision), the migration job, the Cloud Run service, Cloud Scheduler for reminders, custom domains on Cloudflare (DNS-only records), CORS, GitHub environment setup, the first deploy and rollback.

**7. CI proves the image on every PR.** A new `prod-image` job in `ci.yml` lints `Dockerfile.prod` with hadolint, builds it, checks it does not run as root, runs `alembic upgrade head` from the image against the CI Postgres, starts it with `PORT=8080` and calls `/v1/health`. Docker is not installed on the dev machine, so this is where the image is actually exercised.

## Files

| Path | What |
|---|---|
| `docs/decisions/database-host.md` | Cloud SQL vs Neon, with cited prices and a recommendation |
| `backend/Dockerfile.prod` | Production image |
| `backend/Dockerfile`, `backend/.dockerignore` | Comment pointing at the production image; `tmp` ignored |
| `.github/workflows/ci.yml` | `prod-image` job |
| `.github/workflows/deploy.yml` | Deploy to Cloud Run on merge to `main`, switched off until configured |
| `docs/deploy.md` | Empty project to live deploy |
| `README.md` | Short "Deploy" section linking the guide and the decision |

## Tasks

1. Database host decision with prices read from the official pages. Verify: every number in the doc has a source link and the check date.
2. `Dockerfile.prod` and `.dockerignore`. Verify: hadolint passes locally; the `prod-image` CI job builds it, proves a non-root uid, migrates and answers `/v1/health` 200.
3. `prod-image` CI job. Verify: actionlint passes locally; the job is green on the branch push.
4. `deploy.yml`. Verify: actionlint passes; on a push to a branch it does not trigger; on `main` without `DEPLOY_ENABLED` it is skipped (the condition is the only thing gating it, read in the YAML).
5. `docs/deploy.md` and the README section. Verify: every variable in `.env.example` has a row; every paid step is marked; every id the workflow reads is created in a step.
6. Backend checks still pass. Verify: ruff, ruff format, mypy strict and pytest green against the shared test cluster.

## Verify

- Locally: actionlint and hadolint clean (no Docker here), backend checks green.
- On the branch: the `prod-image` CI job green.
- After owner approval and setup (not in this pass): the deploy run is green, `curl https://<api domain>/v1/health` returns 200, the dashboard login works on the live URL, and the scheduler job's first run shows a 200 in its logs.
