from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from ridedesk.api.deps import AdaptersDep, BusinessDep, ConfigDep, SessionDep, unprocessable
from ridedesk.auth import get_owned_business_id
from ridedesk.report_pdf import render_weekly_pdf
from ridedesk.report_summary import ReportSummary, write_summary
from ridedesk.reports import WeekError, WeeklyReport, current_week, parse_week, weekly_report

router = APIRouter(
    tags=["reports"],
    dependencies=[Depends(get_owned_business_id)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
        status.HTTP_404_NOT_FOUND: {"description": "Not the logged-in owner's business"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "Not an ISO week"},
    },
)

PATH = "/businesses/{business_id}/reports/weekly"
WeekQuery = Annotated[
    str | None,
    Query(description="ISO week such as 2026-W49, in the business timezone. Default: this week"),
]


def get_now() -> datetime:
    """The current time. A dependency, so tests can pin it."""
    return datetime.now(UTC)


def get_week(
    business: BusinessDep, now: Annotated[datetime, Depends(get_now)], week: WeekQuery = None
) -> date:
    """The Monday of the requested week, or of the current local week."""
    if week is None:
        return current_week(now, business.timezone)
    try:
        return parse_week(week)
    except WeekError as error:
        raise unprocessable([(("query", "week"), str(error))]) from error


WeekDep = Annotated[date, Depends(get_week)]


@router.get(PATH, response_model=WeeklyReport)
def get_weekly_report(
    business: BusinessDep, config: ConfigDep, session: SessionDep, monday: WeekDep
) -> WeeklyReport:
    """The week's bookings, revenue, payments, busiest days, response time and rides per driver.

    Never calls the model: the summary is its own request, so the report never waits on it.
    """
    return weekly_report(session, business, config, monday)


@router.get(
    f"{PATH}.pdf",
    response_class=Response,
    responses={status.HTTP_200_OK: {"content": {"application/pdf": {}}}},
)
def download_weekly_report(
    business: BusinessDep, config: ConfigDep, session: SessionDep, monday: WeekDep
) -> Response:
    """The same week's report as a PDF download, without the AI summary."""
    report = weekly_report(session, business, config, monday)
    return Response(
        render_weekly_pdf(report, config),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="weekly-report-{report.week}.pdf"'},
    )


@router.post(f"{PATH}/summary", response_model=ReportSummary)
def summarise_weekly_report(
    business: BusinessDep,
    config: ConfigDep,
    adapters: AdaptersDep,
    session: SessionDep,
    monday: WeekDep,
) -> ReportSummary:
    """A short plain-English summary of the week's report, written by the LLM.

    When the call fails, or the summary states a number the report does not
    hold, the answer is still 200, with `summary: null` and `fallback: true`.
    """
    report = weekly_report(session, business, config, monday)
    try:
        return write_summary(session, business.id, adapters.llm, report)
    finally:
        session.commit()  # keep the ai_calls row, whatever happens after the call
