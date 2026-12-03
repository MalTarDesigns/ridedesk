# S-20 plan: README, diagrams and the demo script

## Status

**State:** done (in review as [PR #21](https://github.com/MalTarDesigns/ridedesk/pull/21); AC-3 waits on real AI calls)
**Updated:** 2026-12-03
**Now:** PR #21 is open against `chore/anonymize-client`, waiting to be merged after PR #20.
**Done:** Tasks 1 to 8. Eight 375px screenshots in `img/readme/`. The steps without Docker were run as written from a fresh clone (no README fix needed). The README's curl examples and the cost-per-booking query were run against a seeded database. Backend and frontend checks green.
**Next:** Merge after PR #20. Once an Anthropic key exists, run the Evals workflow (S-17) and the cost query, and put both numbers in the README.
**Blockers:** S-20.AC-3 cannot be met yet: there are no real model calls, because no Anthropic API key exists. The README holds the query that computes it once there are.
**Notes:** Branch `docs/s-20-readme` from `origin/chore/anonymize-client` (PR #20), which sits on S-18 (PR #19). The repo is public: the business is "Example Car Service", domains are example.com, addresses are invented.

Decided now, built later:
- The eval results table stays a placeholder until the first run of the Evals workflow with a real key (S-17).
- Cost per booking is a documented SQL query, not a CLI command: it is read once, by hand, and needs nothing a query cannot do. A command can come later if the number is wanted on a schedule.
- The license is the owner's choice; the README says "to be decided".

## Approach

**1. README restructured, nothing lost.** The new sections come first, in the order a reader needs them: two pitches (hiring manager, business owner), the Mermaid architecture diagram, a feature tour with 375px screenshots, the local run, testing and CI, design decisions in short, adding a vertical, adding a payment method, using the API from another app, eval results, cost per booking, deploy, project status, the demo, then a "Reference" part holding the detailed sections the earlier stories wrote (configuration, adapters, messages, payments, Stripe, reminders, weekly report, the API table, AI intake, evals, dashboard, widget, deploy details). Heading text is kept so existing anchors still work.

**2. Local run in 5 commands or fewer.** With Docker: clone, `docker compose up -d --build --wait`, `seed-demo`. Without Docker, five lines: copy `.env`, sync and migrate, seed, start the API, start the dashboard. The non-Docker path is the one proven from a fresh clone here (no Docker on this machine); CI's `compose-smoke` proves the Docker path on every PR.

**3. Adding a vertical: a funeral home.** A minimal YAML sketch with its own vehicles, trip types, form, prices and agent wording. The README says plainly what needs no code (form, widget, validation, flags, calendar, messages, payments, reminders, reports, intake prompt, Settings) and what would: a pricing rule for package prices, the fixed pricing keys in `TripDetails`, some "ride" wording in the dashboard, and an evals file.

**4. Adding a payment method.** Config only for Zelle-like methods; a config entry plus a module in `backend/ridedesk/adapters/manual/` for custom wording, with a worked example; an online provider implements `PaymentProvider` and passes the payments contract suite.

**5. Using the API from another app.** Versioning, public, owner and machine routes, CORS, and curl examples for a quote and a booking request against the seeded demo business.

**6. Cost per booking (AC-3).** No estimate. A SQL query over `ai_calls` and `bookings` for one business and period, which also counts calls with unknown cost so an understated number is visible.

**7. `docs/design-decisions.md`.** Fourteen sections, each: decision, considered, why, trade-off, where (file paths). Short enough to say out loud.

**8. `docs/demo-script.md`.** Two minutes, timed, screen by screen, with set-up steps and what to cut first.

## Files

| Path | What |
|---|---|
| `README.md` | Restructured, new sections, reference part |
| `docs/design-decisions.md` | Interview talking points |
| `docs/demo-script.md` | The 2-minute Loom script |
| `img/readme/*.png` | Eight 375px screenshots: login, bookings, booking detail, quick-add, inbox, settings prices, weekly report, widget |
| `specs/ridedesk/S-20-readme/plan.md` | This plan |
| `specs/ridedesk/backlog.md` | S-20 section and the Status block |

## Tasks

1. Write the README sections and keep the reference text. Verify: every item of S-20.AC-1 has a heading; every file path named exists; no em dashes or arrow shorthand in prose; no client name.
2. Write `docs/design-decisions.md`. Verify: each section has the five parts and its paths exist.
3. Write `docs/demo-script.md`. Verify: the times add up to 2:00 and each screen exists in the app.
4. Screenshots. Run the backend on a free port with a fresh `ridedesk_s20_dev` database on the shared cluster, seed with `seed-demo`, then create a handful of bookings, a driver and a payment through the API. Start the dashboard with `ng serve` and `RIDEDESK_API_URL`. Capture the eight screens at 375px with Playwright into `img/readme/`, optimized PNGs. Verify: the README images all resolve; no real names, addresses or phone numbers in any shot. Drop the dev database and stop the servers afterwards.
5. Fresh-clone proof (AC-2). `git clone` the branch into the scratchpad and follow the README's non-Docker steps exactly, against a fresh database. Verify: the API answers `/v1/health` 200, login works and the dashboard loads; transcript in `tmp/s20-fresh-clone.txt`.
6. Cost per booking query (AC-3). Verify: the query runs against a migrated database and returns one row (with zero calls it shows 0 cost and a null cost per booking).
7. Checks. Verify: backend ruff, ruff format, mypy and pytest green; frontend lint, format, unit tests and both builds green.
8. Push and open the PR with `--base chore/anonymize-client`. Verify: CI green.

## Verify

- Locally: tasks 4 to 7 above, with output saved under `tmp/s20-*`.
- On the PR: every CI job green. The README renders on GitHub, including the Mermaid diagram.
