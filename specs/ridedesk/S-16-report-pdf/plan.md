# S-16 plan: Weekly report PDF export

## Status

**State:** done, in review
**Updated:** 2026-12-03
**Now:** [PR #17](https://github.com/MalTarDesigns/ridedesk/pull/17), stacked on `feat/s-15-weekly-report` (PR #16, 714867f, the final S-15).
**Done:** Tasks 1 to 5, the PR #17 review changes (see Review changes), and the rebase onto the final S-15. S-15's new per-method `refunded` figure is not shown on the screen, so the PDF leaves it out too; `amount` stays payments less refunds on both. Verify green: ruff, ruff format, mypy strict, pytest 1039 passed and 15 skipped (live provider runs that need keys), `tmp/s16-backend-checks.txt`. Frontend lint, format, 213 dashboard and 29 widget unit tests, both builds green (`tmp/s16-frontend-checks.txt`). Full Playwright suite 17 passed at 375px and 1280px on a fresh database and a freshly started backend (`tmp/s16-e2e.txt`, screenshot `tmp/s16-report-375.png`; rendered samples `tmp/s16-report.pdf`, one page, and `tmp/s16-report-long.pdf`, 100 drivers over four pages). Alembic has one head, `s14_reminders`; no migration.
**Next:** Merge after PR #16.
**Blockers:** None.
**Notes:** No migration. The PDF renders the `WeeklyReport` that `weekly_report()` returns, the same object the screen reads, so the two cannot disagree on a number. Money and durations are formatted in Python to match the screen's `formatMoney` and `formatDuration`, rounding minutes half up as `Math.round` does.

## Approach

**1. Library: fpdf2.** Pure Python, wheels only (its dependencies, Pillow and fontTools, ship manylinux wheels), so the production image needs no extra OS packages. It is the simpler of the two candidates: a few `cell()` and `multi_cell()` calls cover this layout, where ReportLab would mean learning Platypus flowables and styles. Its license is LGPL-3.0, which allows use as an unmodified dependency in any project; ReportLab (BSD) stays the fallback if that ever matters. The test reads the PDF back with pypdf (BSD-3-Clause), a dev dependency only.

**2. `render_weekly_pdf(report, config) -> bytes`** in `ridedesk/report_pdf.py`. A4 in the built-in Helvetica: the business name (config `profile.name`, wrapped when long) and the week's dates, then the sections the config's `reports.metrics` lists, always in the screen's order and with the screen's labels. Text is black; the branding primary and accent colors draw only the rules, so the page stays readable whatever the brand colors are. Money prints as the screen does for USD (`$1,234.50`, `-$50.00`); any other currency prints its ISO code and two decimals (`EUR 1,234.50`), where the screen uses the currency's symbol and minor units. Helvetica covers Latin-1 only, so any other character is replaced with `?` rather than failing the export, and a label wider than its column is cut short with `...`. A long week runs over pages, each heading kept with its first row, with a footer (business, week, page number) on every page. The AI summary is left out: it is generated on request and not stored, and the PDF never calls the model.

**3. Endpoint.** `GET /v1/businesses/{id}/reports/weekly/pdf?week=` next to the JSON report, owner only with the same week dependency (401, 404, 422 as before), and `Cache-Control: private, no-store` like every owner route. It answers `application/pdf` with `Content-Disposition: attachment; filename="weekly-report-2026-W49.pdf"`.

**4. Export button.** A "Download PDF" link just below the week nav, `href` to the endpoint with the `download` attribute. It is a plain GET on the same origin, so the owner cookie goes with it and no blob handling is needed. 44px target, tokens only.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/report_pdf.py` | `render_weekly_pdf()` |
| `backend/ridedesk/api/v1/reports.py` | The PDF endpoint |
| `backend/pyproject.toml`, `uv.lock` | fpdf2, and pypdf in dev |
| `backend/tests/test_report_pdf.py` | Rendering and endpoint tests |
| `frontend/src/app/reports/*` | The export link and its unit test |
| `README.md` | The endpoint |

## Tasks

1. Add fpdf2 and pypdf. Verify: `uv sync` and `uv run python -c "import fpdf, pypdf"`.
2. `render_weekly_pdf()` test first: starts with `%PDF`, extracted text holds the seeded week's bookings total, estimated revenue and collected total, a non-Latin-1 name still renders. Verify: `pytest tests/test_report_pdf.py`.
3. Endpoint: 200 with `application/pdf` and the filename, 401 anonymous, 404 another business, 422 bad week. Verify: `pytest tests/test_report_pdf.py`.
4. Export link with a component test (href carries the business and the week, `download` set). Verify: lint, format, unit tests, build.
5. README, backlog and plan status. Verify: ruff, ruff format, mypy strict and pytest all green.

## Review changes

From the PR #17 review, each fixed test first:

1. **Owner responses could be cached at the edge** (high). A `.pdf` path with no `Cache-Control` is cached by Cloudflare by default. Now every response from a route that depends on `get_current_owner`, refusals included, carries `Cache-Control: private, no-store` (a middleware in `ridedesk/auth.py`), and the route is `/reports/weekly/pdf`. Tests: `tests/test_owner_no_store.py` (the report, its PDF, `/auth/me`, drivers and a 404 carry it; the public config does not).
2. **Long text.** Labels are cut to their column with `...`, measured with `get_string_width`; the business name wraps. Tests: a 120-character driver name keeps its count on the same line; a long business name wraps and reads back whole.
3. **Section order** follows a fixed tuple in the screen's order, filtered by the config. Test: a reversed config order still prints the screen's order.
4. **Money** docs now say what the PDF prints for non-USD currencies (ISO code and two decimals).
5. **Page breaks.** Headings start a new page when their first row would not fit, every page has a footer, and the rule is only drawn where the heading made room. Tests: 100 drivers run to several pages with every count and a footer per page; a sweep of 0 to 44 extra trip types never ends a page on a heading (it fails with the keep-with-next check removed).
6. **Untrusted text.** Driver name, payment method name and trip type label with non-Latin-1 characters render as `?`.
7. **Whole-line assertions** throughout, plus `test_the_pdf_shows_the_same_numbers_as_the_json_report`, which builds the expected lines from the JSON report for the same week.
8. **Download PDF** sits just below the week nav, outside it. Since S-15 keeps the nav on screen while the next week loads, the link is built from the same shown report as the range beside it, so it always downloads the week the bar names.
9. **Production image.** The README says the S-18 image must install with `uv sync --frozen --no-dev`, so pypdf stays out of it.
10. The plan's sentence about colors now says what the PDF does.
