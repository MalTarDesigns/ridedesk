# Deploying RideDesk to Google Cloud Run

Every step from an empty Google Cloud project to a live deploy. Run them in order, once. After that, every merge to `main` deploys by itself through `.github/workflows/deploy.yml`.

Steps marked **[PAID]** create something that can bill. Most stay inside a free tier at RideDesk's size, and the notes say which. Prices were read from Google's and Neon's pricing pages on 2026-12-03 (links in each step and in `docs/decisions/database-host.md`). Re-check them before creating anything.

## What runs where

| Piece | Runs on | Deployed by |
|---|---|---|
| API (`backend/Dockerfile.prod`) | Cloud Run service `ridedesk-api` | `deploy.yml` on merge to `main` |
| Migrations (`alembic upgrade head`, same image) | Cloud Run job `ridedesk-migrate` | `deploy.yml`, before the API |
| Dashboard and widget (Angular, after S-5 and S-10) | Cloud Run service `ridedesk-web`, nginx | `deploy.yml` (job added after S-5) |
| Database | Neon (recommended) or Cloud SQL, see `docs/decisions/database-host.md` | Once, by hand |
| Secrets | Secret Manager | Once, by hand, then new versions as keys change |
| Day-before reminders (S-14) | Cloud Scheduler calling the API | Once, by hand |

The workflow only swaps the image. Service settings (secrets, service account, database connection, scaling) are set by the steps below, so a merge cannot change them by accident.

## Expected monthly cost

| Item | Free allowance | After that |
|---|---|---|
| Cloud Run (API, dashboard, migration job) | 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests a month, per billing account (request-based billing, <https://cloud.google.com/run/pricing>) | Per use |
| Artifact Registry | 0.5 GiB of storage (<https://cloud.google.com/artifact-registry/pricing>) | $0.000136986 per GiB hour, about $0.10 per GiB-month |
| Secret Manager | 6 active secret versions and 10,000 access operations a month (<https://cloud.google.com/secret-manager/pricing>) | $0.000082192 per version hour (about $0.06 per version-month), $0.03 per 10,000 accesses |
| Cloud Scheduler | 3 jobs a month per billing account (<https://cloud.google.com/scheduler/pricing>) | $0.10 per job a month |
| Database | Neon Free: $0 | Neon Launch about $7 a month at RideDesk's use, or Cloud SQL `db-f1-micro` about $9.45 |

Expect the total to be the database plus a few cents until traffic grows. Step 1 adds a budget alert so a surprise shows up in email, not on the invoice.

## Before you start

- [ ] The owner has approved the database host (`docs/decisions/database-host.md`).
- [ ] A Google account with a billing account, and the `gcloud` CLI installed and logged in (`gcloud auth login`).
- [ ] Admin on the GitHub repository (to create the `production` environment and variables).
- [ ] The DNS zone for the custom domains is reachable (for MalTar zones that is Cloudflare).

Set these once in your shell. The names are the ones the rest of this guide and the workflow use.

```bash
export PROJECT_ID="ridedesk-prod"        # must be globally unique; pick a free one
export REGION="us-central1"              # Cloud Run, Artifact Registry, Scheduler
export REPO="ridedesk"                   # Artifact Registry repository
export GITHUB_REPO="MalTarDesigns/ridedesk"
export RUN_SA="ridedesk-run@${PROJECT_ID}.iam.gserviceaccount.com"
export DEPLOY_SA="ridedesk-deploy@${PROJECT_ID}.iam.gserviceaccount.com"
export PLACEHOLDER_IMAGE="us-docker.pkg.dev/cloudrun/container/hello"
```

`us-central1` is a Cloud Run free tier reference region and supports Cloud Run domain mappings (step 13).

## 1. Project, billing and a budget alert **[PAID]**

Linking a billing account is what lets every later resource bill. Nothing costs money until it is created and used.

```bash
gcloud projects create "$PROJECT_ID"
gcloud config set project "$PROJECT_ID"
gcloud billing accounts list
gcloud billing projects link "$PROJECT_ID" --billing-account=BILLING_ACCOUNT_ID
export PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
```

Add a budget with email alerts (Billing, Budgets and alerts, in the console). Budgets themselves are free. A $25 monthly budget with alerts at 50%, 90% and 100% fits the expected spend.

## 2. Enable the APIs

Enabling an API costs nothing by itself.

```bash
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  iam.googleapis.com \
  iamcredentials.googleapis.com \
  sts.googleapis.com \
  cloudscheduler.googleapis.com
# Only if the database is Cloud SQL:
gcloud services enable sqladmin.googleapis.com
```

## 3. Artifact Registry **[PAID above 0.5 GiB]**

```bash
gcloud artifacts repositories create "$REPO" \
  --repository-format=docker --location="$REGION" \
  --description="RideDesk images"
```

Every deploy pushes a new image tagged with the commit SHA. To stay near the free 0.5 GiB, add a cleanup policy that keeps the 10 most recent images (Artifact Registry, the repository, Cleanup policies).

## 4. Service accounts

Two accounts, each with only what it needs:

- `ridedesk-run`: the identity the API and the migration job run as. Reads secrets, and connects to Cloud SQL if that is the database.
- `ridedesk-deploy`: the identity GitHub Actions uses. Pushes images, updates and runs the job, deploys the service.

```bash
gcloud iam service-accounts create ridedesk-run --display-name="RideDesk runtime"
gcloud iam service-accounts create ridedesk-deploy --display-name="RideDesk deploy (GitHub Actions)"

# Deploy account: push images to this repository only
gcloud artifacts repositories add-iam-policy-binding "$REPO" --location="$REGION" \
  --member="serviceAccount:$DEPLOY_SA" --role="roles/artifactregistry.writer"

# Deploy account: deploy services and update and run jobs
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$DEPLOY_SA" --role="roles/run.developer"

# Deploy account: deploy revisions that run as the runtime account
gcloud iam service-accounts add-iam-policy-binding "$RUN_SA" \
  --member="serviceAccount:$DEPLOY_SA" --role="roles/iam.serviceAccountUser"

# Runtime account, only if the database is Cloud SQL
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$RUN_SA" --role="roles/cloudsql.client"
```

The runtime account gets access to each secret in step 7, one secret at a time, rather than to every secret in the project.

## 5. Workload Identity Federation for GitHub Actions

GitHub Actions signs in to Google with a short-lived OIDC token. There is no JSON key to leak or rotate. The pool only accepts tokens from this repository, and the deploy account only trusts tokens issued to jobs in its `production` environment.

```bash
gcloud iam workload-identity-pools create github \
  --location=global --display-name="GitHub Actions"

gcloud iam workload-identity-pools providers create-oidc ridedesk \
  --location=global --workload-identity-pool=github \
  --display-name="ridedesk repository" \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
  --attribute-condition="assertion.repository == '${GITHUB_REPO}'"

gcloud iam service-accounts add-iam-policy-binding "$DEPLOY_SA" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principal://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/subject/repo:${GITHUB_REPO}:environment:production"

# The value for the GCP_WIF_PROVIDER variable in step 10:
gcloud iam workload-identity-pools providers describe ridedesk \
  --location=global --workload-identity-pool=github --format='value(name)'
```

Reference: <https://github.com/google-github-actions/auth#workload-identity-federation-through-a-service-account>.

## 6. Database

Follow the option the owner approved.

### Option A: Neon (recommended) **[Free plan $0; Launch is PAID]**

1. Create a Neon account and a project named `ridedesk`, Postgres 16 or later, in the region closest to `$REGION` (for `us-central1`, an AWS US East region).
2. Create a database `ridedesk` and a role `ridedesk` (the default role works too).
3. Copy two connection strings from the Connect dialog: the **pooled** one (host contains `-pooler`) for the API and the **direct** one for migrations. Change the scheme from `postgresql://` to `postgresql+psycopg://` and keep the query string (`sslmode=require`).
4. Before the widget goes live, move the project to the Launch plan (step 14, owner decision). On Free, using up the monthly 100 CU-hours suspends the database until the next month.

### Option B: Cloud SQL **[PAID, about $9.45 a month]**

Shared core machine types are Enterprise edition only, and PostgreSQL 16 defaults to Enterprise Plus, so the edition must be given.

```bash
gcloud sql instances create ridedesk-db \
  --database-version=POSTGRES_16 --edition=ENTERPRISE --tier=db-f1-micro \
  --region="$REGION" --storage-type=SSD --storage-size=10 \
  --backup-start-time=08:00
gcloud sql databases create ridedesk --instance=ridedesk-db
read -rs DB_PASSWORD && gcloud sql users create ridedesk --instance=ridedesk-db --password="$DB_PASSWORD" && unset DB_PASSWORD
export SQL_CONNECTION=$(gcloud sql instances describe ridedesk-db --format='value(connectionName)')
```

The connection string uses the Unix socket Cloud Run mounts, and is the same for the API and the migration job:

```
postgresql+psycopg://ridedesk:PASSWORD@/ridedesk?host=/cloudsql/PROJECT_ID:REGION:ridedesk-db
```

## 7. Secrets and settings **[PAID above 6 secret versions]**

Every variable in `.env.example`, and how production gets it:

| Variable | In production | Where |
|---|---|---|
| `RIDEDESK_DATABASE_URL` | Pooled Neon URL, or the Cloud SQL socket URL | Secret `ridedesk-database-url` |
| `RIDEDESK_DATABASE_URL` (migration job only) | Direct Neon URL. With Cloud SQL, reuse `ridedesk-database-url` | Secret `ridedesk-database-url-direct` |
| `RIDEDESK_TEST_DATABASE_URL` | Not set. Tests only | |
| `RIDEDESK_ENV` | `production`. Baked into `Dockerfile.prod`, so it is on even if the service does not set it. In production the guard (S-11) refuses `mock` email and SMS providers | Image default |
| `RIDEDESK_MAPS_PROVIDER` | `google` (real distances; the mock makes them up, so per-mile prices would be wrong) | Plain env var on the service |
| `RIDEDESK_GOOGLE_MAPS_API_KEY` | Google Maps Platform key with the Routes API enabled. Restrict it to that API | Secret `ridedesk-google-maps-api-key` |
| `RIDEDESK_CALENDAR_PROVIDER` | `database` (availability from confirmed bookings, shared by every instance) | Plain env var on the service |
| `RIDEDESK_EMAIL_PROVIDER` | `resend` | Plain env var on the service |
| `RIDEDESK_RESEND_API_KEY` | Resend API key | Secret `ridedesk-resend-api-key` |
| `RIDEDESK_EMAIL_FROM` | Sender, for example `Justified Transport <bookings@<verified domain>>`. The domain must be verified in Resend | Plain env var on the service |
| `RIDEDESK_SMS_PROVIDER` | `disabled` until an SMS provider exists. The guard refuses `mock`, and `disabled` refuses every send instead of pretending it went | Plain env var on the service |
| `RIDEDESK_PAYMENTS_PROVIDER` | `mock` until S-13 adds Stripe (the mock only creates links nobody can pay; manual methods do not use it) | Plain env var on the service |
| `RIDEDESK_LLM_PROVIDER` | `anthropic` | Plain env var on the service |
| `RIDEDESK_ANTHROPIC_API_KEY` | Anthropic API key | Secret `ridedesk-anthropic-api-key` |
| `RIDEDESK_CORS_DEV_ORIGINS` | `[]`. The default allows the local widget test pages; in production each business lists its own website in its config (S-10) | Plain env var on the service |
| `RIDEDESK_SESSION_COOKIE_SECURE` | `true` (the default). The owner login cookie is sent over HTTPS only | Plain env var on the service |

Provider names and settings are not secret, so they are plain env vars. Anything that is a key, password or signing secret goes in Secret Manager. Variables still to come (Stripe keys and the webhook signing secret in S-13, the reminder secret in S-14) get a row here and the same treatment when they land, and `.env.example` stays the list to check against.

Create a secret without the value touching your shell history or the screen:

```bash
read -rs DB_URL && printf '%s' "$DB_URL" | gcloud secrets create ridedesk-database-url --data-file=- && unset DB_URL
read -rs DB_URL && printf '%s' "$DB_URL" | gcloud secrets create ridedesk-database-url-direct --data-file=- && unset DB_URL

# The same for each API key in the table above
for name in ridedesk-google-maps-api-key ridedesk-resend-api-key ridedesk-anthropic-api-key; do
  read -rs KEY && printf '%s' "$KEY" | gcloud secrets create "$name" --data-file=- && unset KEY
done

for secret in ridedesk-database-url ridedesk-database-url-direct \
    ridedesk-google-maps-api-key ridedesk-resend-api-key ridedesk-anthropic-api-key; do
  gcloud secrets add-iam-policy-binding "$secret" \
    --member="serviceAccount:$RUN_SA" --role="roles/secretmanager.secretAccessor"
done
```

To rotate a value later, add a version (`gcloud secrets versions add NAME --data-file=-`) and disable the old one. The service reads `:latest` when a new revision starts, so redeploy (or run the workflow) after a rotation.

## 8. Migration job **[PAID above the Cloud Run free tier]**

Created once with a public placeholder image. The first workflow run swaps in the real image; the command stays.

```bash
gcloud run jobs create ridedesk-migrate \
  --image="$PLACEHOLDER_IMAGE" --region="$REGION" \
  --service-account="$RUN_SA" \
  --command=alembic --args=upgrade,head \
  --set-secrets=RIDEDESK_DATABASE_URL=ridedesk-database-url-direct:latest \
  --max-retries=0 --task-timeout=5m
# Cloud SQL only: add --set-cloudsql-instances="$SQL_CONNECTION"
```

The deploy runs this job and waits for it before the new API revision is deployed. If it fails, the deploy stops and the running revision is untouched. Migrations must stay backward compatible with the revision that is still serving: add columns and tables first, remove old ones in a later release.

## 9. API service **[PAID above the Cloud Run free tier]**

```bash
gcloud run deploy ridedesk-api \
  --image="$PLACEHOLDER_IMAGE" --region="$REGION" \
  --service-account="$RUN_SA" \
  --allow-unauthenticated \
  --cpu=1 --memory=512Mi --min-instances=0 --max-instances=1 \
  --set-secrets=RIDEDESK_DATABASE_URL=ridedesk-database-url:latest,RIDEDESK_GOOGLE_MAPS_API_KEY=ridedesk-google-maps-api-key:latest,RIDEDESK_RESEND_API_KEY=ridedesk-resend-api-key:latest,RIDEDESK_ANTHROPIC_API_KEY=ridedesk-anthropic-api-key:latest \
  --set-env-vars='^;^RIDEDESK_MAPS_PROVIDER=google;RIDEDESK_CALENDAR_PROVIDER=database;RIDEDESK_EMAIL_PROVIDER=resend;RIDEDESK_EMAIL_FROM=Justified Transport <bookings@VERIFIED_DOMAIN>;RIDEDESK_SMS_PROVIDER=disabled;RIDEDESK_PAYMENTS_PROVIDER=mock;RIDEDESK_LLM_PROVIDER=anthropic;RIDEDESK_CORS_DEV_ORIGINS=[]'
# Cloud SQL only: add --add-cloudsql-instances="$SQL_CONNECTION"
```

- `--allow-unauthenticated`: the widget on the business's website calls the API from customers' browsers. The API does its own auth for owner routes (S-5).
- `--min-instances=0` keeps it inside the free tier. The first request after an idle spell waits for a cold start (plus the Neon resume). Set `--min-instances=1` later if that delay matters; an idle instance then bills around the clock.
- `--max-instances=1` for v1. Owner login throttling (S-5) keeps its failed-attempt counts in the process's memory, so with several instances an attacker gets a fresh count on each one. Keep one instance until those counts move to the database; one instance is plenty for one business. It also caps cost and database connections.
- `--set-env-vars` starts with `^;^` so `;` separates the variables: the `[]` value and the sender name would otherwise clash with gcloud's comma separator. Replace `VERIFIED_DOMAIN` with the domain verified in Resend.
- `RIDEDESK_ENV` is not set here because the image already sets it to `production`. Do not override it.
- Change providers later with `gcloud run services update ridedesk-api --update-env-vars=...` (for example `RIDEDESK_PAYMENTS_PROVIDER` once S-13 lands, or `RIDEDESK_SMS_PROVIDER` once an SMS provider exists).

## 10. GitHub environment and variables

```bash
gh api -X PUT "repos/$GITHUB_REPO/environments/production"

gh variable set GCP_PROJECT_ID    --env production --body "$PROJECT_ID"
gh variable set GCP_REGION        --env production --body "$REGION"
gh variable set GCP_ARTIFACT_REPO --env production --body "$REPO"
gh variable set GCP_DEPLOY_SA     --env production --body "$DEPLOY_SA"
gh variable set GCP_WIF_PROVIDER  --env production --body "projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/providers/ridedesk"
gh variable set CLOUD_RUN_SERVICE --env production --body "ridedesk-api"
gh variable set MIGRATE_JOB       --env production --body "ridedesk-migrate"
```

None of these are secrets: they are names, and the identity behind them only trusts this repository's `production` jobs. The workflow needs no GitHub secrets.

In the repository settings, under Environments, `production`: limit deployment branches to `main`, and optionally add the owner as a required reviewer so each deploy waits for a click.

Last, switch the workflow on. Until this is set, the deploy job shows as skipped on every merge.

```bash
gh variable set DEPLOY_ENABLED --body true
```

## 11. First deploy and check

```bash
gh workflow run deploy.yml --ref main
gh run watch
```

The run builds the image, pushes it, runs the migrations, deploys the API and calls `/v1/health`, failing if it is not 200. Check it yourself too:

```bash
API_URL=$(gcloud run services describe ridedesk-api --region="$REGION" --format='value(status.url)')
curl -i "$API_URL/v1/health"     # expect 200 and {"status":"ok","database":"ok"}
```

Save that output as the proof for S-18.AC-3.

## 12. Dashboard and widget (after S-5 and S-10) **[PAID above the Cloud Run free tier]**

Recommended design, built once `frontend/` exists:

- `frontend/Dockerfile`: a Node build stage (`npm ci`, `ng build` for the dashboard and the widget), then `nginxinc/nginx-unprivileged`, which runs as non-root and listens on 8080.
- nginx serves the dashboard with an `index.html` fallback for client-side routes, `Cache-Control: no-cache` on `index.html`, and long caching on hashed file names.
- The widget bundle is served under `/widget/` with `Access-Control-Allow-Origin: *`. An Angular Element bundle is an ES module, and browsers fetch cross-origin module scripts in CORS mode, so the business's website cannot load it without that header.
- The API base URL is read at runtime from `/config.json`, rendered by nginx from an env var when the container starts, so the same image works in every environment.
- Deployed as Cloud Run service `ridedesk-web` (`--allow-unauthenticated`), by a second job in `deploy.yml` that builds `frontend/Dockerfile` the same way as the API.

Why not Cloud Storage plus Cloud CDN: HTTPS and a custom domain there need a global external Application Load Balancer, billed per forwarding rule hour ($0.025 an hour for up to 5 rules, about $18 a month, <https://cloud.google.com/vpc/network-pricing>), a fixed cost larger than the rest of the stack. One business's traffic does not need a CDN.

## 13. Custom domains

Three ways to put a domain on a Cloud Run service (<https://cloud.google.com/run/docs/mapping-custom-domains>):

| Option | Cost | Status |
|---|---|---|
| Cloud Run domain mapping | Free | Preview. Google says it is not recommended for production because of latency issues. Available in `us-central1` |
| Global external Application Load Balancer | **[PAID]** about $18 a month for the forwarding rule, plus traffic | Google's recommended option |
| Firebase Hosting in front of Cloud Run | Free tier, then per use | GA |

Suggested start: domain mapping, since it is free and RideDesk's traffic is small, and move to the load balancer if response times suffer. Owner decision (step 14).

With domain mapping, for an API at `api.<domain>` and the dashboard at `app.<domain>`:

```bash
gcloud beta run domain-mappings create --service=ridedesk-api --domain="api.<domain>" --region="$REGION"
gcloud beta run domain-mappings create --service=ridedesk-web --domain="app.<domain>" --region="$REGION"
gcloud beta run domain-mappings describe --domain="api.<domain>" --region="$REGION"   # shows the DNS records to add
```

Add the records it shows (for a subdomain, a `CNAME` to `ghs.googlehosted.com`). **On Cloudflare, set each record to DNS only (grey cloud).** With the proxy on, Google cannot issue the managed certificate. Verify with `dig +short api.<domain>` and `curl -I https://api.<domain>/v1/health` once the certificate is issued.

Put the API and the dashboard under the same registrable domain. If S-5's owner login uses a cookie, that keeps it a same-site cookie.

## 14. CORS, webhooks, reminders, and the owner's go-live decisions

**CORS (S-10).** `RIDEDESK_CORS_DEV_ORIGINS` is `[]` in production (step 9), so the local widget test pages cannot call the API. Each business's own website origin is set in its config (Settings), which is what lets the widget on that site call the public booking routes. No wildcard on the API.

**Stripe webhook (after S-13) [Stripe fees apply per payment].** In the Stripe dashboard, add an endpoint at the webhook path S-13 adds on `https://api.<domain>`, store its signing secret as a new Secret Manager secret, grant `ridedesk-run` access as in step 7, and attach it with `gcloud run services update ridedesk-api --update-secrets=...`.

**Reminder job (after S-14) [PAID above 3 jobs per billing account].** Cloud Scheduler calls the reminder endpoint with its secret header. Path, header name and secret come from S-14; the values below are placeholders.

```bash
# The secret the API checks, stored as in step 7 and attached to the service:
read -rs REMINDER_SECRET && printf '%s' "$REMINDER_SECRET" | gcloud secrets create ridedesk-reminder-secret --data-file=-
gcloud secrets add-iam-policy-binding ridedesk-reminder-secret \
  --member="serviceAccount:$RUN_SA" --role="roles/secretmanager.secretAccessor"
gcloud run services update ridedesk-api --region="$REGION" \
  --update-secrets=<SETTING_FROM_S14>=ridedesk-reminder-secret:latest

# The scheduler job sends the same value in the header. Hourly; S-14's window decides
# which rides are due, and its idempotency makes repeated calls safe.
gcloud scheduler jobs create http ridedesk-reminders \
  --location="$REGION" --schedule="0 * * * *" --time-zone="America/New_York" \
  --uri="https://api.<domain><REMINDER_PATH_FROM_S14>" --http-method=POST \
  --headers="<HEADER_FROM_S14>=${REMINDER_SECRET}"
unset REMINDER_SECRET

# Proof for S-18.AC-5: run it once and check it got a 200
gcloud scheduler jobs run ridedesk-reminders --location="$REGION"
gcloud logging read 'resource.type="cloud_run_revision" AND httpRequest.requestUrl:"<REMINDER_PATH_FROM_S14>"' --limit=5
```

The header value is visible to anyone who can view the scheduler job in this project, so keep project access to the owner and the developer.

**Owner decisions before go-live:**

- [ ] Database host approved (`docs/decisions/database-host.md`), and Neon moved to Launch before the widget goes live.
- [ ] Real provider accounts and keys: Google Maps Platform (Routes API), Resend with a verified sender domain, Anthropic. SMS stays `disabled` until an SMS provider is chosen; payments stay `mock` until S-13 (Stripe) merges.
- [ ] One API instance for v1 (step 9), or move the login throttle counts to the database before raising it.
- [ ] Domain names for the API and the dashboard, and domain mapping vs the load balancer (step 13).
- [ ] Whether deploys wait for a required reviewer (step 10).

## Rollback

A bad API revision: send traffic back to the previous one. Cloud Run keeps old revisions, so this takes seconds and needs no build.

```bash
gcloud run revisions list --service=ridedesk-api --region="$REGION"
gcloud run services update-traffic ridedesk-api --region="$REGION" --to-revisions=REVISION_NAME=100
```

The next deploy from `main` sends all traffic to the new revision again, so fix forward on `main` (or revert the commit) before merging anything else.

A bad migration: migrations are written to be backward compatible, so the previous revision keeps working on the new schema, and the fix is a new migration. If a downgrade is truly needed, run the job with different arguments for one execution:

```bash
gcloud run jobs execute ridedesk-migrate --region="$REGION" --args=downgrade,-1 --wait
```

Before any migration that drops or rewrites data, take a restore point: a Neon branch from the current state, or an on-demand Cloud SQL backup (`gcloud sql backups create --instance=ridedesk-db`).
