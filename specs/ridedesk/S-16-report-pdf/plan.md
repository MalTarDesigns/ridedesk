# S-16 plan: Weekly report PDF export

## Status

**State:** done, rebased, waiting for the PR
**Updated:** 2026-12-03
**Now:** Branch `feat/s-16-report-pdf` is pushed, with no PR yet. It sits on `feat/s-15-weekly-report` (d01bc54), after S-15's rebase onto S-14.
**Done:** Tasks 1 to 5, then the rebase. The PDF now carries S-15's driver names and card payments with no renderer change beyond showing `name or "Unassigned"` as the screen does; the totals test checks "Collected $525.50", "Card $60.00", "Ali Khan 2" and "Ben Ortiz 2". Rows are 6 mm so a full seeded week stays on one A4 page. Verify green: ruff, ruff format, mypy strict, pytest 823 passed and 14 skipped (live provider runs that need keys), `tmp/s16-backend-checks.txt`. Frontend lint, format, 195 dashboard and 22 widget unit tests, both builds green (`tmp/s16-frontend-checks.txt`). Full Playwright suite 16 passed at 375px and 1280px against a seeded backend (`tmp/s16-e2e.txt`, screenshot `tmp/s16-report-375.png`, rendered sample `tmp/s16-report.pdf`). Alembic has one head, `s14_reminders`.
**Next:** Open the PR onto `feat/s-15-weekly-report` when the coordinator says.
**Blockers:** None.
**Notes:** No migration. The PDF renders the `WeeklyReport` that `weekly_report()` returns, the same object the screen reads, so the two cannot disagree on a number. Money and durations are formatted in Python to match the screen's `formatMoney` and `formatDuration`, rounding minutes half up as `Math.round` does.

## Approach

**1. Library: fpdf2.** Pure Python, wheels only (its dependencies, Pillow and fontTools, ship manylinux wheels), so the production image needs no extra OS packages. It is the simpler of the two candidates: a page, a few `cell()` calls and its built-in `table()` cover this layout, where ReportLab would mean learning Platypus flowables and styles. Its license is LGPL-3.0, which allows use as an unmodified dependency in any project; ReportLab (BSD) stays the fallback if that ever matters. The test reads the PDF back with pypdf (BSD-3-Clause), a dev dependency only.

**2. `render_weekly_pdf(report, config) -> bytes`** in `ridedesk/report_pdf.py`. One page in the built-in Helvetica: the business name (config `profile.name`) and the week's dates in the branding primary color, then one section per metric the config lists, in the same order and with the same labels as the screen. Money is formatted like the screen (`$1,234.50` for USD, the code before the amount for other currencies). Helvetica covers Latin-1 only, so any other character in a name or label is replaced rather than failing the export. The AI summary is left out: it is generated on request and not stored, and the PDF never calls the model.

**3. Endpoint.** `GET /v1/businesses/{id}/reports/weekly.pdf?week=` next to the JSON report, owner only with the same week dependency (401, 404, 422 as before). It answers `application/pdf` with `Content-Disposition: attachment; filename="weekly-report-2026-W49.pdf"`.

**4. Export button.** A "Download PDF" link in the week bar, `href` to the endpoint with the `download` attribute. It is a plain GET on the same origin, so the owner cookie goes with it and no blob handling is needed. 44px target, tokens only.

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
