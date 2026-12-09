# Deploying RideDesk to Google Cloud Run

Every step from an empty Google Cloud project to a live deploy. Run them in order, once. After that, every merge to `main` deploys by itself through `.github/workflows/deploy.yml`.

Steps marked **[PAID]** create something that can bill. Most stay inside a free tier at RideDesk's size, and the notes say which. Prices were read from Google's and Neon's pricing pages on 2026-12-03 (links in each step and in `docs/decisions/database-host.md`). Re-check them before creating anything.

## What runs where

| Piece | Runs on | Deployed by |
|---|---|---|
| API (`backend/Dockerfile.prod`) | Cloud Run service `ridedesk-api` | `deploy.yml` on merge to `main` |
| Release command (`alembic upgrade head`, then `check-configs`, same image) | Cloud Run job `ridedesk-migrate` | `deploy.yml`, before the API |
| Dashboard and widget (`frontend/Dockerfile.prod`), and the `/v1` proxy to the API | Cloud Run service `ridedesk-web`, nginx | `deploy.yml`, after the API |
| Database | Neon (recommended) or Cloud SQL, see `docs/decisions/database-host.md` | Once, by hand |
| Secrets | Secret Manager | Once, by hand, then new versions as keys change |
| Day-before reminders (S-14) | Cloud Scheduler calling the API every 15 minutes | Once, by hand |

The workflow only swaps the image. Service settings (secrets, service account, database connection, scaling) are set by the steps below, so a merge cannot change them by accident.

## Expected monthly cost

| Item | Free allowance | After that |
|---|---|---|
| Cloud Run (API, dashboard, migration job) | 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests a month, per billing account (request-based billing, <https://cloud.google.com/run/pricing>) | Per use |
| Artifact Registry | 0.5 GiB of storage (<https://cloud.google.com/artifact-registry/pricing>) | $0.000136986 per GiB hour, about $0.10 per GiB-month |
| Secret Manager | 6 active secret versions and 10,000 access operations a month (<https://cloud.google.com/secret-manager/pricing>) | $0.000082192 per version hour (about $0.06 per version-month), $0.03 per 10,000 accesses |
| Cloud Scheduler | 3 jobs a month per billing account (<https://cloud.google.com/scheduler/pricing>) | $0.10 per job a month |
| Database | Neon Free: $0 (the reminder job uses about 61 of its 100 CU-hours, step 6) | Neon Launch at least about $6.80 a month with the reminder job, or Cloud SQL `db-f1-micro` about $9.45 |

Expect the total to be the database plus a few cents until traffic grows. Step 1 adds a budget alert so a surprise shows up in email, not on the invoice.

## Before you start

- [ ] The owner has approved the database host (`docs/decisions/database-host.md`).
- [ ] A Google account with a billing account, and the `gcloud` CLI installed and logged in (`gcloud auth login`).
- [ ] Admin on the GitHub repository (to create the `production` environment and variables).
- [ ] The DNS zone for the custom domains is reachable (for example, in Cloudflare).

Set these once in your shell. The names are the ones the rest of this guide and the workflow use.

```bash
export PROJECT_ID="ridedesk-prod"        # must be globally unique; pick a free one
export REGION="us-central1"              # Cloud Run, Artifact Registry, Scheduler
export REPO="ridedesk"                   # Artifact Registry repository
export GITHUB_REPO="MalTarDesigns/ridedesk"
export RUN_SA="ridedesk-run@${PROJECT_ID}.iam.gserviceaccount.com"
export DEPLOY_SA="ridedesk-deploy@${PROJECT_ID}.iam.gserviceaccount.com"
export WEB_SA="ridedesk-web@${PROJECT_ID}.iam.gserviceaccount.com"
export PLACEHOLDER_IMAGE="us-docker.pkg.dev/cloudrun/container/hello"
```

`us-central1` is a Cloud Run free tier reference region and supports Cloud Run domain mappings (step 14).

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

Three accounts, each with only what it needs:

- `ridedesk-run`: the identity the API and the migration job run as. Reads secrets, and connects to Cloud SQL if that is the database.
- `ridedesk-web`: the identity the web service (nginx) runs as. It gets no roles at all, apart from reading its one secret (step 7). Without it, the web service would run as the project's default compute account, which usually holds broad Editor rights.
- `ridedesk-deploy`: the identity GitHub Actions uses. Pushes images, updates and runs the job, deploys the services.

```bash
gcloud iam service-accounts create ridedesk-run --display-name="RideDesk runtime"
gcloud iam service-accounts create ridedesk-web --display-name="RideDesk web (nginx), no roles"
gcloud iam service-accounts create ridedesk-deploy --display-name="RideDesk deploy (GitHub Actions)"

# Deploy account: push images to this repository only
gcloud artifacts repositories add-iam-policy-binding "$REPO" --location="$REGION" \
  --member="serviceAccount:$DEPLOY_SA" --role="roles/artifactregistry.writer"

# Deploy account: deploy services and update and run jobs
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$DEPLOY_SA" --role="roles/run.developer"

# Deploy account: deploy revisions that run as the runtime and web accounts
for sa in "$RUN_SA" "$WEB_SA"; do
  gcloud iam service-accounts add-iam-policy-binding "$sa" \
    --member="serviceAccount:$DEPLOY_SA" --role="roles/iam.serviceAccountUser"
done

# Runtime account, only if the database is Cloud SQL
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$RUN_SA" --role="roles/cloudsql.client"
```

The runtime account gets access to each secret in step 7, one secret at a time, rather than to every secret in the project.

## 5. Workload Identity Federation for GitHub Actions

GitHub Actions signs in to Google with a short-lived OIDC token. There is no JSON key to leak or rotate. The provider only accepts tokens from this repository, owned by this owner (checked by its numeric id, which survives a rename, unlike the name), for a run on `main`. The deploy account only trusts tokens issued to jobs in its `production` environment. GitHub's token claims (`repository`, `repository_owner_id`, `ref`) are listed at <https://docs.github.com/en/actions/reference/security/oidc>.

```bash
export GITHUB_OWNER_ID=$(gh api "repos/$GITHUB_REPO" --jq .owner.id)

gcloud iam workload-identity-pools create github \
  --location=global --display-name="GitHub Actions"

gcloud iam workload-identity-pools providers create-oidc ridedesk \
  --location=global --workload-identity-pool=github \
  --display-name="ridedesk repository" \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.repository_owner_id=assertion.repository_owner_id,attribute.ref=assertion.ref" \
  --attribute-condition="assertion.repository == '${GITHUB_REPO}' && assertion.repository_owner_id == '${GITHUB_OWNER_ID}' && assertion.ref == 'refs/heads/main'"

gcloud iam service-accounts add-iam-policy-binding "$DEPLOY_SA" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principal://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/subject/repo:${GITHUB_REPO}:environment:production"

# The value for the GCP_WIF_PROVIDER variable in step 11:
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
4. Before the widget goes live, move the project to the Launch plan (go-live checklist). On Free, using up the monthly 100 CU-hours suspends the database until the next month.

**The reminder job keeps Neon awake at least 8 hours a day.** Cloud Scheduler calls the reminder endpoint every 15 minutes (step 15), each call queries the database, and Neon suspends only after 5 idle minutes, so the compute runs at least 5 minutes in every 15: about 243 hours a month, or about 61 CU-hours at the smallest size (0.25 CU). On Launch that floor is about $6.45 a month of compute at $0.106 per CU-hour, before any real use and before storage. On Free it uses about 61 of the 100 monthly CU-hours, leaving about 39 (about 156 hours at 0.25 CU) for the dashboard, the widget and everything else. A longer interval lowers the floor (hourly is about 15 CU-hours) at the cost of reminders going out later. Prices from <https://neon.com/pricing>, checked 2026-12-03.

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

Every setting the API reads (`backend/ridedesk/settings.py`, listed in `.env.example`), and its production value. Keys and passwords go in Secret Manager; everything else is a plain env var on the service.

| Variable | Production value | Where |
|---|---|---|
| `RIDEDESK_ENV` | `production`. Baked into `Dockerfile.prod`, so it holds even if the service forgets it. Production refuses `mock` email and SMS and requires `RIDEDESK_JOB_SECRET` at startup | Image default, do not override |
| `RIDEDESK_DATABASE_URL` | Pooled Neon URL, or the Cloud SQL socket URL | Secret `ridedesk-database-url` |
| `RIDEDESK_DATABASE_URL` (migration job only) | Direct Neon URL. With Cloud SQL, reuse `ridedesk-database-url` | Secret `ridedesk-database-url-direct` |
| `RIDEDESK_SESSION_COOKIE_SECURE` | `true` (the default). The owner's session cookie is HTTPS only. Never `false` in production | Default |
| `RIDEDESK_OWNER_ORIGINS` | `["https://app.<domain>"]`, the dashboard's public origin, plus the web service's `run.app` URLs while they are in use. A service has two: the one `gcloud run services describe` prints (`https://ridedesk-web-<hash>-<region code>.a.run.app`) and the deterministic one (`https://ridedesk-web-PROJECT_NUMBER.REGION.run.app`, <https://cloud.google.com/run/docs/triggering/https-request>); list each that people open. The API sees nginx's Host, not the browser's, so owner writes are checked against this list. Values are normalized (lowercase scheme and host, no trailing slash); anything with a path is refused at startup | Env var |
| `RIDEDESK_TRUSTED_PROXY_HOPS` | `2` with the record DNS-only, `3` behind the Cloudflare proxy (see "How requests flow"). These values follow from how each proxy is expected to append to `X-Forwarded-For`; Google's and Cloudflare's documentation do not state it outright, so they are unverified until the mandatory check in step 12 passes | Env var |
| `RIDEDESK_PROXY_SECRET` | A random hex value of at least 32 characters (`openssl rand -hex 32`). nginx sends it in `X-RideDesk-Proxy`; only requests carrying it are read with every hop, anything else with one (Cloud Run's front end). Required in production above 1 hop. Hex only, since nginx's config quotes it | Secret `ridedesk-proxy-secret`, also given to the web service as `PROXY_SECRET` |
| `RIDEDESK_CORS_DEV_ORIGINS` | `[]`, set explicitly. It is empty unless set; local runs and CI set it to the widget test pages. In production each business lists its own website in `widget.allowed_origins` | Env var |
| `RIDEDESK_MAPS_PROVIDER` | `google`. The mock makes distances up, so per-mile prices would be wrong | Env var |
| `RIDEDESK_GOOGLE_MAPS_API_KEY` | Google Maps Platform key, Routes API only, with a daily quota (go-live checklist) | Secret `ridedesk-google-maps-api-key` |
| `RIDEDESK_CALENDAR_PROVIDER` | `database` (the default): availability from confirmed bookings | Default |
| `RIDEDESK_EMAIL_PROVIDER` | `resend` | Env var |
| `RIDEDESK_RESEND_API_KEY` | Resend API key, sending access only | Secret `ridedesk-resend-api-key` |
| `RIDEDESK_EMAIL_FROM` | `Example Car Service <bookings@VERIFIED_DOMAIN>`. The domain must be verified in Resend | Env var |
| `RIDEDESK_SMS_PROVIDER` | `disabled` until an SMS provider exists. Production refuses `mock`; `disabled` refuses every send openly | Env var |
| `RIDEDESK_PAYMENTS_PROVIDER` | `stripe`. One Stripe account in v1: every business's card payments go to the account behind the key below, which is right while RideDesk serves one business. A second business taking cards needs Stripe Connect first (README, Payments) | Env var |
| `RIDEDESK_STRIPE_SECRET_KEY` | Live secret key (`sk_live_...`, or a restricted `rk_live_...`). Accepted only when `RIDEDESK_ENV=production` | Secret `ridedesk-stripe-secret-key` |
| `RIDEDESK_STRIPE_WEBHOOK_SECRET` | The `whsec_...` signing secret of the endpoint made in step 15 | Secret `ridedesk-stripe-webhook-secret` |
| `RIDEDESK_LLM_PROVIDER` | `anthropic`. `google` or `openai` also work, with the matching key below and a `RIDEDESK_LLM_MODEL` of `google:<model>` or `openai:<model>` (README, AI intake). Use a paid key in production: Google may use prompts sent with a free Gemini key to improve its products, and they hold customer details | Env var |
| `RIDEDESK_ANTHROPIC_API_KEY` | Anthropic API key. For another provider, see "Another model provider" under step 7 | Secret `ridedesk-anthropic-api-key` |
| `RIDEDESK_LLM_MODEL` | Default `claude-sonnet-5-5`; set only to change model, as `<provider>:<model>` | Default |
| `RIDEDESK_LLM_TIMEOUT_SECONDS` | Default `20` | Default |
| `RIDEDESK_JOB_SECRET` | A random value of at least 32 characters (`openssl rand -hex 32` gives 64); production refuses to start with a shorter one. Cloud Scheduler sends it in `X-RideDesk-Job-Secret` (step 15) | Secret `ridedesk-job-secret` |
| `RIDEDESK_TEST_DATABASE_URL` | Not set. Tests only | |
| `RIDEDESK_OWNER_PASSWORD` | Not set on the service. Read only by the `create-owner` command (step 13) | |

**Another model provider.** To run on Gemini or OpenAI instead of Claude, three things change, and the rest of this guide stays the same:

- In the secrets loop below, create `ridedesk-gemini-api-key` (or `ridedesk-openai-api-key`) in place of `ridedesk-anthropic-api-key`.
- In the API service's `--set-secrets`, map `RIDEDESK_GEMINI_API_KEY=ridedesk-gemini-api-key:latest` (or `RIDEDESK_OPENAI_API_KEY=ridedesk-openai-api-key:latest`) in place of the Anthropic entry.
- In `--set-env-vars`, set `RIDEDESK_LLM_PROVIDER=google` and `RIDEDESK_LLM_MODEL=google:gemini-3.5-flash-lite` (or `openai` and `openai:<model>`).

**A public demo on a free Gemini key.** A free key costs nothing, but Google may use what it is sent to improve its products. Only made-up data may reach it. Online booking requests from the widget are sent to the model for drafts, so a demo on a free key must not take real requests: keep the widget off real websites, and tell visitors on the demo page not to enter real names, phones or emails. The free tier also has daily limits; past them, AI calls fail as `rate_limited` and each feature falls back until the limit resets. A deploy that takes real customers uses a paid key.

The web service reads two variables of its own: `API_UPSTREAM` (the API service's URL) and `PORT` (set by Cloud Run).

Create each secret without the value touching your shell history or the screen (paste, then Enter):

```bash
for name in ridedesk-database-url ridedesk-database-url-direct \
    ridedesk-google-maps-api-key ridedesk-resend-api-key ridedesk-anthropic-api-key \
    ridedesk-stripe-secret-key ridedesk-job-secret ridedesk-proxy-secret; do
  echo "Value for $name:"
  read -rs VALUE && printf '%s' "$VALUE" | gcloud secrets create "$name" --data-file=- && unset VALUE
  gcloud secrets add-iam-policy-binding "$name" \
    --member="serviceAccount:$RUN_SA" --role="roles/secretmanager.secretAccessor"
done
```

The web service reads `ridedesk-proxy-secret` too:

```bash
gcloud secrets add-iam-policy-binding ridedesk-proxy-secret \
  --member="serviceAccount:$WEB_SA" --role="roles/secretmanager.secretAccessor"
```

`ridedesk-stripe-webhook-secret` is created in step 15, once the Stripe endpoint exists. That makes 9 secrets: the 8 the app reads, plus the proxy secret. Secret Manager bills per active version (enabled or disabled) beyond 6 free per billing account, at about $0.06 a version a month, so 9 single-version secrets cost about $0.18 a month (<https://cloud.google.com/secret-manager/pricing>).

**Rotating a value.** Add a version, redeploy so the services read it (`:latest` is read when a revision starts), then **destroy** the old version. A disabled version still counts as active and is still billed; a destroyed one is free and cannot be read again (<https://cloud.google.com/sdk/gcloud/reference/secrets/versions/destroy>).

```bash
read -rs VALUE && printf '%s' "$VALUE" | gcloud secrets versions add NAME --data-file=- && unset VALUE
gh workflow run deploy.yml --ref main      # or: gcloud run services update ... to start a new revision
gcloud secrets versions destroy OLD_VERSION --secret=NAME
```

Rotating `ridedesk-job-secret` also needs the scheduler's header changed in the same step (step 15), or every reminder call fails with 401 until it is. Rotating `ridedesk-proxy-secret` needs both services redeployed; until both run the new value, browser traffic is read with one hop.

## 8. Migration job **[PAID above the Cloud Run free tier]**

Created once with a public placeholder image. The first workflow run swaps in the real image; the command stays.

```bash
gcloud run jobs create ridedesk-migrate \
  --image="$PLACEHOLDER_IMAGE" --region="$REGION" \
  --service-account="$RUN_SA" \
  --command=sh --args="-c,alembic upgrade head && python -m ridedesk.cli check-configs" \
  --set-secrets=RIDEDESK_DATABASE_URL=ridedesk-database-url-direct:latest,RIDEDESK_JOB_SECRET=ridedesk-job-secret:latest \
  --set-env-vars=RIDEDESK_EMAIL_PROVIDER=resend,RIDEDESK_SMS_PROVIDER=disabled \
  --max-retries=0 --task-timeout=5m
# Cloud SQL only: add --set-cloudsql-instances="$SQL_CONNECTION"
```

The job runs the release command: migrate, then `check-configs`, which validates every business's stored config against this release's schema and exits 1 naming each business and field that fails. `deploy.yml` sets the same command on every deploy (`RELEASE_COMMAND`), runs the job and waits. If either part fails, the deploy stops before the new API revision is deployed, and the running revision is untouched. The image starts in production mode, whose settings check refuses mock email and SMS and needs the job secret, so the job carries the same provider names and secret as the service even though it sends nothing. Migrations must stay backward compatible with the revision that is still serving: add columns and tables first, remove old ones in a later release.

## 9. API service **[PAID above the Cloud Run free tier]**

```bash
gcloud run deploy ridedesk-api \
  --image="$PLACEHOLDER_IMAGE" --region="$REGION" \
  --service-account="$RUN_SA" \
  --allow-unauthenticated \
  --cpu=1 --memory=512Mi --min-instances=0 --max-instances=1 \
  --set-secrets=RIDEDESK_DATABASE_URL=ridedesk-database-url:latest,RIDEDESK_GOOGLE_MAPS_API_KEY=ridedesk-google-maps-api-key:latest,RIDEDESK_RESEND_API_KEY=ridedesk-resend-api-key:latest,RIDEDESK_ANTHROPIC_API_KEY=ridedesk-anthropic-api-key:latest,RIDEDESK_STRIPE_SECRET_KEY=ridedesk-stripe-secret-key:latest,RIDEDESK_JOB_SECRET=ridedesk-job-secret:latest,RIDEDESK_PROXY_SECRET=ridedesk-proxy-secret:latest \
  --set-env-vars='^;^RIDEDESK_MAPS_PROVIDER=google;RIDEDESK_EMAIL_PROVIDER=resend;RIDEDESK_EMAIL_FROM=Example Car Service <bookings@VERIFIED_DOMAIN>;RIDEDESK_SMS_PROVIDER=disabled;RIDEDESK_PAYMENTS_PROVIDER=stripe;RIDEDESK_LLM_PROVIDER=anthropic;RIDEDESK_CORS_DEV_ORIGINS=[];RIDEDESK_TRUSTED_PROXY_HOPS=2'
# Cloud SQL only: add --add-cloudsql-instances="$SQL_CONNECTION"
export API_URL=$(gcloud run services describe ridedesk-api --region="$REGION" --format='value(status.url)')
```

- **One instance for v1 (`--max-instances=1`).** Owner login throttling (S-5) keeps its failed-attempt counts in the process's memory, so with several instances each one counts separately and a guesser gets several times the attempts. One instance is plenty for one business. Raise the cap only after the counts move to the database. It also caps cost and database connections.
- `--allow-unauthenticated`: Cloud Scheduler calls it directly, and browsers and Stripe reach it through the web service. The API does its own auth for owner routes.
- `--min-instances=0` keeps it inside the free tier. The first request after an idle spell waits for a cold start (plus the Neon resume). `--min-instances=1` removes that, but an idle instance then bills around the clock.
- `--set-env-vars` starts with `^;^` so `;` separates the variables: `[]` and the sender name would otherwise clash with gcloud's comma separator. Replace `VERIFIED_DOMAIN`.
- `RIDEDESK_OWNER_ORIGINS` is set in step 10, once the web service's URL is known.
- The placeholder image ignores all of this; the first deploy (step 12) starts the real API with it.

## 10. Web service: dashboard and widget **[PAID above the Cloud Run free tier]**

`frontend/Dockerfile.prod` builds the dashboard and the widget with Node 24 and serves them with `nginxinc/nginx-unprivileged` (uid 101, listening on `$PORT`). Its config is `frontend/nginx/`:

- **The dashboard** is a single-page app: any path that is not a file gets `index.html`, sent with `Cache-Control: no-cache` so a release shows up on the next load. Build files with a content hash in the name are cached for a year.
- **`/v1/` is proxied to the API, never served by nginx** (`location ^~ /v1/`, so no other location can take a `/v1` path). The dashboard calls relative `/v1/...` URLs, so the browser sees one origin: the session cookie stays first-party and the dashboard needs no CORS. nginx sets `Host` to the API's own host (Cloud Run routes on it), which is why the API needs `RIDEDESK_OWNER_ORIGINS`. It verifies the API's TLS certificate against the system CA bundle (`proxy_ssl_verify on`, depth 3), re-resolves the API's name every 60 seconds through the container's DNS server instead of once at start, and adds `X-RideDesk-Proxy` with the proxy secret, replacing any value the client sent.
- **The widget** is at a stable path, `/ridedesk-widget.js`, with `Access-Control-Allow-Origin: *` (browsers fetch a cross-origin ES module in CORS mode) and `Cache-Control: public, max-age=300`, so a release reaches every site within five minutes. It calls `/v1` on the origin it was loaded from, so its API calls go through the same proxy.
- **Security headers** on every response: a Content Security Policy (`default-src 'self'`, no inline scripts, inline styles allowed because Angular writes component styles into `<style>` tags, `https:` images for business logos, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, HSTS, and a `Permissions-Policy` that keeps the microphone for quick-add dictation. For the CSP to hold, the dashboard's production build turns off critical CSS inlining, which would otherwise add an inline script.

Why not Cloud Storage plus Cloud CDN: HTTPS and a custom domain there need a global external Application Load Balancer, billed per forwarding rule hour ($0.025 an hour for up to 5 rules, about $18 a month, <https://cloud.google.com/vpc/network-pricing>), a fixed cost larger than the rest of the stack.

```bash
gcloud run deploy ridedesk-web \
  --image="$PLACEHOLDER_IMAGE" --region="$REGION" \
  --service-account="$WEB_SA" \
  --allow-unauthenticated \
  --cpu=1 --memory=256Mi --min-instances=0 --max-instances=2 \
  --set-env-vars="API_UPSTREAM=$API_URL" \
  --set-secrets=PROXY_SECRET=ridedesk-proxy-secret:latest
export WEB_URL=$(gcloud run services describe ridedesk-web --region="$REGION" --format='value(status.url)')

# The API accepts owner writes from the web service's origin. Add the custom domain in step 14.
gcloud run services update ridedesk-api --region="$REGION" \
  --update-env-vars="^;^RIDEDESK_OWNER_ORIGINS=[\"$WEB_URL\"]"
```

The container refuses to start without `API_UPSTREAM` or `PROXY_SECRET` (`frontend/nginx/15-resolver.envsh`), so a misconfigured revision fails its deploy instead of serving a broken proxy. `--service-account` (<https://cloud.google.com/sdk/gcloud/reference/run/deploy>) runs it as `ridedesk-web`, which has no roles beyond reading the proxy secret.

### How requests flow

- **Browsers talk only to the web service**: the owner on the dashboard, and customers through the widget on the business's website. nginx serves the files and proxies `/v1/` to the API.
- **Cloud Scheduler calls the API service directly**, on its `run.app` URL. Stripe's webhook goes through the web domain, so Cloudflare can allowlist Stripe's addresses (step 15).
- **The client's IP address.** Each Google front end appends the address it received a request from to `X-Forwarded-For`, and nginx passes the header on unchanged. A browser request therefore reaches the API with the real client two entries from the right: the web service's front end added it, the API's front end then added nginx's address. Hence `RIDEDESK_TRUSTED_PROXY_HOPS=2`. With the Cloudflare proxy on (go-live checklist), Cloudflare is expected to add one more entry first, making it `3`. **These numbers are unverified from documentation:** neither Google's Cloud Run docs nor Cloudflare's state exactly how each appends, so the check in step 12 is mandatory before go-live, and again after any change in front of the services. The login throttle and the public widget limits use this address (`backend/ridedesk/client_ip.py`); everything further left came from the client and is ignored. uvicorn's own proxy header handling is turned off in the image, because with every proxy trusted it would take the leftmost entry, which the client writes.
- **Direct calls to the API.** A request that skips nginx and calls the API's `run.app` URL has passed one front end only, so a configured hop count of 2 would read an entry the caller wrote. nginx therefore sends the proxy secret in `X-RideDesk-Proxy`, and the API trusts every configured hop only for requests carrying it (compared in constant time); anything else is read with one hop, the address Cloud Run's front end appended, which the caller cannot forge.
- **Remaining gap:** with the Cloudflare proxy on (3 hops), someone who calls the web service's `run.app` URL directly skips Cloudflare but still passes through nginx, so the request carries the secret and the API reads an entry the caller wrote. They can then spread failed logins and public requests over made-up addresses; the per-email login count still limits guesses against the owner's account. Two ways to close it, both follow-ups: turn off the web service's default `run.app` URLs once the custom domain works, so Cloudflare is the only way in (Cloud Run supports disabling them, <https://cloud.google.com/run/docs/triggering/https-request>), or restrict the API's ingress to internal traffic from the web service.

## 11. GitHub environment and variables

The environment is created with its branch lock in the same call: only branches matching a custom policy may deploy to it, and the second call adds `main` as that policy (<https://docs.github.com/en/rest/deployments/environments>, <https://docs.github.com/en/rest/deployments/branch-policies>). With the `assertion.ref` check in step 5, a branch other than `main` is refused twice: by GitHub before the job starts, and by Google when it asks for a token.

```bash
gh api -X PUT "repos/$GITHUB_REPO/environments/production" --input - <<'JSON'
{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
JSON
gh api -X POST "repos/$GITHUB_REPO/environments/production/deployment-branch-policies" \
  -f name=main -f type=branch

gh variable set GCP_PROJECT_ID        --env production --body "$PROJECT_ID"
gh variable set GCP_REGION            --env production --body "$REGION"
gh variable set GCP_ARTIFACT_REPO     --env production --body "$REPO"
gh variable set GCP_DEPLOY_SA         --env production --body "$DEPLOY_SA"
gh variable set GCP_WIF_PROVIDER      --env production --body "projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/providers/ridedesk"
gh variable set CLOUD_RUN_SERVICE     --env production --body "ridedesk-api"
gh variable set CLOUD_RUN_WEB_SERVICE --env production --body "ridedesk-web"
gh variable set CLOUD_RUN_WEB_SA      --env production --body "$WEB_SA"
gh variable set MIGRATE_JOB           --env production --body "ridedesk-migrate"
```

None of these are secrets: they are names, and the identity behind them only trusts this repository's `production` jobs. The workflow needs no GitHub secrets.

Optionally, in the repository settings, under Environments, `production`, add the owner as a required reviewer so each deploy waits for a click.

Last, switch the workflow on. Until this is set, the deploy jobs show as skipped on every merge.

```bash
gh variable set DEPLOY_ENABLED --body true
```

## 12. First deploy and checks

```bash
gh workflow run deploy.yml --ref main
gh run watch
```

The `backend` job builds and pushes the API image, runs the release job, deploys the new API revision with no traffic and the tag `candidate` (`--no-traffic --tag candidate`), checks `/v1/health` on the tagged URL (`https://candidate---...`), and only then moves all traffic to it (`gcloud run services update-traffic --to-latest`). If the check fails, the previous revision keeps serving. The `web` job does the same for the dashboard and widget, checking `/` and `/v1/health` through the proxy. Flags: <https://cloud.google.com/sdk/gcloud/reference/run/deploy>, <https://cloud.google.com/sdk/gcloud/reference/run/services/update-traffic>, tagged URLs: <https://cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration>. Check it yourself too, and save the output as the proof for S-18.AC-3:

```bash
curl -i "$API_URL/v1/health"                     # 200, {"status":"ok","database":"ok"}
curl -i "$WEB_URL/v1/health"                     # the same, through nginx
curl -sI "$WEB_URL/ridedesk-widget.js" | grep -i 'access-control-allow-origin'
```

Then log in to the dashboard at `$WEB_URL` with the owner account from step 13.

**Check the client IP setting (mandatory, before go-live).** The hop values in step 7 are unverified from documentation, and a wrong one either lets anyone dodge the per-address limits or locks every customer out together. From a network you can afford to lock out for 15 minutes, send ten failed logins for made-up emails, each with a different spoofed `X-Forwarded-For`, then an eleventh:

```bash
for i in $(seq 1 11); do
  curl -s -o /dev/null -w '%{http_code} ' -X POST "$WEB_URL/v1/auth/login" \
    -H 'Content-Type: application/json' -H "X-Forwarded-For: 10.0.0.$i" \
    -d "{\"email\":\"ip-check-$i@example.com\",\"password\":\"not-the-real-password\"}"
done; echo
```

- Ten `401` then `429`: the spoofed entries were ignored and your address was counted. Correct.
- Eleven `401`: the hop count is too high (it is reading the spoofed entries). Lower `RIDEDESK_TRUSTED_PROXY_HOPS` by one.
- Then try one login from a different network (a phone on mobile data). A `429` there means the hop count is too low (it is counting nginx's address, which would lock everyone out together). Raise it by one.

## 13. Create the business and its owner

No command creates a real business yet, so insert the row once (Neon's SQL editor, or `psql` with the direct URL without `+psycopg`):

```sql
INSERT INTO businesses (id, slug, name, timezone, vertical)
VALUES (gen_random_uuid(), 'example-car-service', 'Example Car Service', 'America/New_York', 'car_service');
```

Then create the owner from a checkout of the repo, against the direct URL. The password is prompted for, so it never lands in shell history:

```bash
cd backend
read -rs RIDEDESK_DATABASE_URL && export RIDEDESK_DATABASE_URL   # the direct URL, postgresql+psycopg://...
uv run python -m ridedesk.cli create-owner --business example-car-service --email OWNER_EMAIL
unset RIDEDESK_DATABASE_URL
```

With Cloud SQL, run the same through the Cloud SQL Auth Proxy. Then set the business's website in `widget.allowed_origins` (see the README, Booking widget) so its widget may call the API.

## 14. Custom domain

Only the web service needs one (`app.<domain>`): browsers and Stripe reach the API through it, and Cloud Scheduler uses the API's `run.app` URL.

| Option | Cost | Status (<https://cloud.google.com/run/docs/mapping-custom-domains>) |
|---|---|---|
| Cloud Run domain mapping | Free | Preview. Google says it is not recommended for production because of latency issues. Available in `us-central1` |
| Global external Application Load Balancer | **[PAID]** about $18 a month for the forwarding rule, plus traffic | Google's recommended option |
| Firebase Hosting in front of Cloud Run | Free tier, then per use | GA |

Suggested start: domain mapping, since it is free and the traffic is small. Owner decision (go-live checklist).

```bash
gcloud beta run domain-mappings create --service=ridedesk-web --domain="app.<domain>" --region="$REGION"
gcloud beta run domain-mappings describe --domain="app.<domain>" --region="$REGION"   # shows the DNS record to add
```

Add the record it shows (for a subdomain, a `CNAME` to `ghs.googlehosted.com`) as **DNS only (grey cloud)** on Cloudflare: Google cannot issue its managed certificate through the Cloudflare proxy. Verify with `dig +short app.<domain>` and `curl -I https://app.<domain>/v1/health` once the certificate is issued.

Then add the domain to the API's owner origins (keep the `run.app` one until nobody uses it):

```bash
gcloud run services update ridedesk-api --region="$REGION" \
  --update-env-vars="^;^RIDEDESK_OWNER_ORIGINS=[\"https://app.<domain>\",\"$WEB_URL\"]"
```

The business's script tag uses the same domain:

```html
<script type="module" src="https://app.<domain>/ridedesk-widget.js"></script>
<ridedesk-booking-widget business-id="BUSINESS_ID"></ridedesk-booking-widget>
```

## 15. Stripe webhook and the reminder job

**Stripe [Stripe fees apply per payment].** One Stripe account in v1 (see step 7). In the Stripe Dashboard (live mode), Developers, Webhooks, add an endpoint:

- URL: `https://app.<domain>/v1/webhooks/stripe`, through Cloudflare and nginx, so the allowlist below applies. (`$API_URL/v1/webhooks/stripe` also works, without the allowlist.)
- Events: `checkout.session.completed` (a card payment), `refund.created` and `refund.updated` (refunds made in Stripe), and `charge.dispute.created` (a chargeback, which flags the booking for the owner). Nothing else.
- API version: the one the backend's Stripe SDK pins, `2026-11-18.endive` (README, Stripe test mode). Stripe advises matching it.

The signature check is what makes the webhook safe; an IP allowlist at the proxy adds a second layer. In Cloudflare, add a WAF custom rule on the zone: when the URI path equals `/v1/webhooks/stripe` and the source IP is not in Stripe's webhook list, block. Stripe publishes the list at <https://docs.stripe.com/ips> ("Webhook notifications", also as `https://stripe.com/files/ips/ips_webhooks.txt`); keep the rule in step with it.

Store its signing secret and attach it:

```bash
read -rs VALUE && printf '%s' "$VALUE" | gcloud secrets create ridedesk-stripe-webhook-secret --data-file=- && unset VALUE
gcloud secrets add-iam-policy-binding ridedesk-stripe-webhook-secret \
  --member="serviceAccount:$RUN_SA" --role="roles/secretmanager.secretAccessor"
gcloud run services update ridedesk-api --region="$REGION" \
  --update-secrets=RIDEDESK_STRIPE_WEBHOOK_SECRET=ridedesk-stripe-webhook-secret:latest
```

Pay one small live link and refund it to prove the round trip (the booking moves to paid, the payment shows once).

**Reminders [PAID above 3 jobs per billing account; this is one].** Cloud Scheduler calls `POST /v1/jobs/reminders` every 15 minutes with the job secret in `X-RideDesk-Job-Secret`. The job is idempotent (a ride never gets two reminders), so overlapping or repeated calls are safe.

```bash
JOB_SECRET=$(gcloud secrets versions access latest --secret=ridedesk-job-secret)
gcloud scheduler jobs create http ridedesk-reminders \
  --location="$REGION" --schedule="*/15 * * * *" --time-zone="Etc/UTC" \
  --uri="$API_URL/v1/jobs/reminders" --http-method=POST \
  --headers="X-RideDesk-Job-Secret=${JOB_SECRET}" \
  --attempt-deadline=60s
unset JOB_SECRET

# Proof for S-18.AC-5: run it once and check the API answered 200
gcloud scheduler jobs run ridedesk-reminders --location="$REGION"
gcloud logging read 'resource.type="cloud_run_revision" AND httpRequest.requestUrl:"/v1/jobs/reminders"' --limit=5
```

The header value is visible to anyone who can view the scheduler job in this project, so keep project access to the owner and the developer.

When the job secret is rotated (step 7), change the header in the same sitting (<https://cloud.google.com/sdk/gcloud/reference/scheduler/jobs/update/http>):

```bash
JOB_SECRET=$(gcloud secrets versions access latest --secret=ridedesk-job-secret)
gcloud scheduler jobs update http ridedesk-reminders --location="$REGION" \
  --update-headers="X-RideDesk-Job-Secret=${JOB_SECRET}"
unset JOB_SECRET
```

Follow-up: Cloud Scheduler can instead send a Google-signed OIDC token (`--oidc-service-account-email`), which the API would verify. That removes the shared secret from the job's configuration and the rotation step, at the cost of token verification code in the API.

## Go-live checklist

Before the widget goes on the business's website. Each item names who does it.

- [ ] **Database host approved** (`docs/decisions/database-host.md`), and Neon moved to Launch. Owner.
- [ ] **Cloudflare rate-limit rule** on `app.<domain>`, for `/v1/*` (for example 60 requests a minute per IP, block for 10 minutes), plus a tighter one on `/v1/auth/login`. Owner or developer. This needs the record proxied (orange cloud): first let Google issue the certificate with the record DNS-only (step 14), then turn the proxy on with SSL/TLS mode Full (strict), and set `RIDEDESK_TRUSTED_PROXY_HOPS=3` and rerun the check in step 12. About 60 days later, confirm Google renewed the certificate (`gcloud beta run domain-mappings describe`); if renewal fails behind the proxy, move the domain to the load balancer. Cloudflare's own docs give the rule options for the zone's plan.
- [ ] **Cloudflare cache rules leave the API alone.** Owner routes answer with `Cache-Control: private, no-store` (S-16), and the dashboard's `index.html` with `no-cache`. Cloudflare does not cache JSON or HTML by default; do not add a Cache Rule that caches `/v1/*` or one that overrides the origin's `Cache-Control` (an Edge TTL that ignores it, or "cache everything") on paths other than `/ridedesk-widget.js` and hashed build files. Owner or developer.
- [ ] **Stripe webhook allowlist** at Cloudflare (step 15). Owner or developer.
- [ ] **Turnstile on the widget.** Cloudflare Turnstile on the widget's submit, with the token checked by the API before a booking is saved. Not built: it needs a widget change and a server-side check (a follow-up story). Until then the widget's honeypot field and the rate limits are the bot protection. Developer.
- [ ] **Google Maps key restricted, with a daily quota. Blocks go-live.** The widget prices a trip from anyone on the internet, and each quote can call the Routes API, so the per-address limits alone do not cap the bill. In Google Cloud, APIs and Services, Credentials: restrict the key to the Routes API only. In Quotas, set a daily request cap on the Routes API well above a normal day's quotes. Add a budget with alerts on the billing account that pays for Maps. Do not put the widget on a live site until all three are in place. Owner.
- [ ] **`check-configs` runs on every deploy**, inside the migration job (step 8), and fails the deploy when a stored config no longer validates. To check before merging, run `uv run python -m ridedesk.cli check-configs` against the production database (direct URL, as in step 13). Developer.
- [ ] **Eval run with a real key.** Add the repository secret for the provider to evaluate (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `OPENAI_API_KEY`; a free Gemini key works, since the eval samples are made up), run the Evals workflow (manual trigger) with its `model` input as `<provider>:<model>`, and copy the table into the README's "Eval results". Developer.
- [ ] **Scheduler OIDC (follow-up).** Replace the reminder job's shared-secret header with a Google-signed OIDC token checked by the API (step 15). Developer.
- [ ] **AI call retention.** `ai_calls` keeps prompts and replies, which hold customer names, phones and addresses. A scheduled purge or redaction after a set number of days is the follow-up from the S-17 plan; Cloud Scheduler from step 15 can drive it like the reminders. Decide the number of days before real customers book. Owner decides, developer builds.
- [ ] **One API instance** (step 9) until login throttle counts move to the database. Developer.
- [ ] **Domain and hosting choice** for the custom domain (step 14). Owner.
- [ ] **Required reviewer on deploys** (step 11), yes or no. Owner.
- [ ] **SMS provider** chosen, or SMS stays `disabled`. Owner.
- [ ] **Embedding on the business's website (S-19)** is blocked until the client's site details (URL and the platform it runs on) arrive. Then set `widget.allowed_origins` to that origin and add the script tag from step 14. Owner.

## Rollback

A bad API revision: send traffic back to the previous one. Cloud Run keeps old revisions, so this takes seconds and needs no build.

```bash
gcloud run revisions list --service=ridedesk-api --region="$REGION"
gcloud run services update-traffic ridedesk-api --region="$REGION" --to-revisions=REVISION_NAME=100
```

The web service rolls back the same way (`ridedesk-web`). The next deploy from `main` sends all traffic to the new revision again, so fix forward on `main` (or revert the commit) before merging anything else.

A bad migration: migrations are written to be backward compatible, so the previous revision keeps working on the new schema, and the fix is a new migration. If a downgrade is truly needed, run the job with different arguments for one execution. The job's command is `sh`, so the arguments are a whole `-c` script, and this execution skips `check-configs` (<https://cloud.google.com/sdk/gcloud/reference/run/jobs/execute>, `--args` overrides the arguments for one execution):

```bash
gcloud run jobs execute ridedesk-migrate --region="$REGION" --args="-c,alembic downgrade -1" --wait
```

Before any migration that drops or rewrites data, take a restore point: a Neon branch from the current state, or an on-demand Cloud SQL backup (`gcloud sql backups create --instance=ridedesk-db`).
