# Decision: where the production database runs

**Status:** awaiting owner approval
**Date:** 2026-12-03
**Story:** S-18 (S-18.AC-1: the choice is recorded with its reason and approved before any paid resource is created)

## Question

The API runs on Cloud Run. Its PostgreSQL database can run on Google Cloud SQL or on Neon. Which one, at RideDesk's size: one business, a few bookings a day, an owner dashboard and a website widget, idle most of the night.

## Options compared

1. **Cloud SQL for PostgreSQL 16**, the smallest instance (`db-f1-micro`, shared core, Enterprise edition).
2. **Neon** serverless Postgres, Free plan or the lowest paid plan (Launch).

## Prices

All prices were read from the official pricing pages on **2026-12-03**, in USD. Cloud SQL prices are for Iowa (`us-central1`), the region the page shows by default. Monthly figures use 730 hours a month.

### Cloud SQL (source: <https://cloud.google.com/sql/pricing>)

| Item | Listed price | Per month |
|---|---|---|
| `db-f1-micro` instance (shared vCPU, 0.6 GiB RAM) | $0.0105 per hour | $7.67 |
| `db-g1-small` instance (shared vCPU, 1.7 GiB RAM), next size up | $0.035 per hour | $25.55 |
| SSD storage | $0.000232877 per GiB hour | $0.17 per GiB, so $1.70 for 10 GiB |
| Backups (space used) | $0.000109589 per GiB hour | $0.08 per GiB |

- The page notes that shared CPU machine types (`db-f1-micro` and `db-g1-small`) **are not covered by the Cloud SQL SLA**.
- Shared core is an Enterprise edition machine type. For PostgreSQL 16 the default edition is Enterprise Plus, in both `gcloud` and the console, so the instance must be created with `--edition=ENTERPRISE` (source: <https://cloud.google.com/sql/docs/postgres/editions-intro>).
- The instance bills every hour it runs. There is no scale to zero.

**Estimate for RideDesk:** `db-f1-micro` with 10 GiB SSD and about 1 GiB of backups is about **$9.45 a month**, every month, whatever the traffic.

### Neon (source: <https://neon.com/pricing>)

| Item | Free | Launch (usage based) |
|---|---|---|
| Monthly fee | $0, no credit card | No fixed fee listed, billed on usage |
| Compute | 100 CU-hours per project per month | $0.106 per CU-hour |
| Compute size | Up to 2 CU (8 GB RAM) | Up to 16 CU (64 GB RAM) |
| Scale to zero | After 5 minutes idle, cannot be turned off | After 5 minutes idle, can be disabled |
| Storage | 1 GB per project | $0.35 per GB-month |
| Instant restore (history window) | No charge, up to 6 hours, limited to 1 GB of change history | Up to 7 days, $0.20 per GB-month of change history |
| Network transfer (egress) | 5 GB per project per month | 500 GB per project per month, then $0.09 per GB |

- One CU is about 4 GB of RAM with its CPU. The smallest compute is 0.25 CU.
- **On Free, using up the 100 CU-hours or the 5 GB of transfer suspends the compute until the next billing period.** For a production booking system that is an outage, not a slowdown.
- Neon's own example for an always-on database: with scale to zero disabled, the minimum is about 182.5 CU-hours a month (730 hours at 0.25 CU).

**The reminder job sets a floor.** Cloud Scheduler calls the reminder endpoint every 15 minutes (S-14, `docs/deploy.md` step 15), each call queries the database, and Neon suspends only after 5 idle minutes, so the compute is awake at least 5 minutes in every 15: about 8 hours a day, 243 hours a month, about 61 CU-hours at 0.25 CU.

**Estimate for RideDesk on Launch:** that floor is about $6.45 a month of compute, plus 1 GB of storage at $0.35, so **at least about $6.80 a month**, and more with real use (the owner's dashboard and customers' quotes keep it awake longer, and busy moments scale it above 0.25 CU). Always on, it would be about 182.5 CU-hours, $19.35, plus storage. The real figure shows in Neon's usage page after the first month.

**On Free,** the reminder job alone uses about 61 of the 100 monthly CU-hours, leaving about 39 (about 156 hours at 0.25 CU) for everything else. That is enough for setup and the owner's trial, and another reason to move to Launch before the widget goes live. A longer interval lowers the floor (hourly is about 15 CU-hours) at the cost of later reminders.

### Cloud Run, for context (source: <https://cloud.google.com/run/pricing>)

Request-based billing has a monthly free tier of 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests (based on `us-central1`), shared across the billing account. At RideDesk's traffic the API and the dashboard should stay inside it, so the database is the main cost.

## Cold starts and connections from Cloud Run

| | Cloud SQL | Neon |
|---|---|---|
| Idle behaviour | Always running, no wake-up delay | Compute suspends after 5 minutes idle and resumes on the next query "within a few hundred milliseconds" (<https://neon.com/docs/introduction/scale-to-zero>) |
| First request after a quiet night | Cloud Run cold start only | Cloud Run cold start plus the database resume |
| How Cloud Run connects | Built-in Cloud SQL connection: `--add-cloudsql-instances`, a Unix socket at `/cloudsql/PROJECT:REGION:INSTANCE`, service account needs the Cloud SQL Client role (<https://cloud.google.com/sql/docs/postgres/connect-run>) | Over the internet with TLS (`sslmode=require`), using a connection string in Secret Manager |
| Connection limits | Each Cloud Run instance can open up to 100 connections to Cloud SQL; the small tiers allow few connections in total, so cap Cloud Run max instances | Pooled endpoint (PgBouncer, transaction mode) accepts up to 10,000 client connections (<https://neon.com/docs/connect/connection-pooling>) |
| Migrations | Same socket | Use the direct (unpooled) connection string. Neon's docs list schema migrations and session advisory locks under "use a direct connection" |
| Access control | IAM on the instance, private to the project | Database password in the connection string |

The app already handles both cases: the engine uses `pool_pre_ping=True`, so a connection Neon closed while the compute slept is replaced instead of failing a request, and `connect_timeout=3` gives a resuming compute enough time while still letting `/v1/health` answer 503 quickly when the database is really down. psycopg 3 uses protocol-level prepared statements, which Neon's PgBouncer supports (SQL-level `PREPARE` is the unsupported kind).

## Backups and restore

- **Cloud SQL:** automated daily backups, billed at $0.08 per GiB used, with point-in-time recovery available. Restoring creates or overwrites an instance.
- **Neon:** restore to any point inside the history window, by branching from that moment, which takes seconds and leaves the current data untouched. On Free the window is up to 6 hours, limited to 1 GB of change history, at no charge; on Launch up to 7 days, at $0.20 per GB-month of change history (<https://neon.com/docs/introduction/plans>, "Instant restore", checked 2026-12-03). Free has 1 manual snapshot; Launch lists 100, at $0.09 per GB-month.
- **Either way:** a nightly `pg_dump` to storage the owner controls is cheap insurance and is a follow-up, not part of S-18.

## Other points

- **Vendors:** Cloud SQL keeps everything in one Google project and one bill. Neon adds a second account, a second bill and a dependency outside Google Cloud.
- **Region:** for Neon, choose the Neon region closest to the Cloud Run region (for `us-central1`, an AWS US East region) to keep each query's round trip short. Confirm the list in the Neon console when creating the project.
- **Dev and preview databases:** Neon branches give a full copy of production data for testing a migration, at no extra compute while idle. Cloud SQL would need a second paid instance or a restore.
- Google also offers a Cloud SQL free trial instance (<https://cloud.google.com/sql/pricing>, "Cloud SQL free trial"). It is a trial, not a free tier, so it was not considered for production.

## Recommendation

**Neon.** Start on the **Free** plan while the deploy is being set up and the owner tries the dashboard, then move to **Launch before the widget goes live** on the business's website.

Why:

1. **Cost follows use.** RideDesk is idle most of the day. Neon Launch has a floor of about $6.80 a month with the reminder job running every 15 minutes, against about $9.45 for the smallest Cloud SQL instance, and Free costs nothing during setup. The smallest Cloud SQL tier that is not shared core would cost far more.
2. **Neither side has an SLA at this price.** The only Cloud SQL instance in this range is shared core, which Google excludes from the SLA, and Neon's pricing page lists SLAs on its Scale plan, not on Free or Launch.
3. **Restore is easier.** Restoring to a point in time is a branch, not a new instance.
4. **Launch removes the one real risk of Free.** On Free, using up the monthly compute suspends the database until the next month. On Launch there is no such stop, and scale to zero can be turned off if wake-up delay ever matters.

What it costs us: a second vendor and account, a password-based connection string instead of IAM, and a resume delay of a few hundred milliseconds on the first query after 5 idle minutes. If the owner prefers a single Google bill and IAM-only access, Cloud SQL `db-f1-micro` is the fallback, at about $9.45 a month, and only `docs/deploy.md` step 6 changes.

## Approval

- [x] Owner approves the recommendation, or picks Cloud SQL. Nothing is created until this box is ticked.

Approved on December 4, 2026: Neon, starting on the Free plan, with the project in `aws-us-east-2` (AWS US East, Ohio). Neon has no Google Cloud regions, and Ohio is the closest to Cloud Run's `us-central1` (Iowa). The project runs Postgres 16, the version CI tests against, with a database and role named `ridedesk`. The project is created and both connection strings (pooled and direct) work. It holds no tables yet: the deploy's migration job creates them. Move to the Launch plan before the widget goes live.
