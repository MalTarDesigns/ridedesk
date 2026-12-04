"""The owner's weekly report: every number is one plain SQL query over a week.

A week is an ISO week in the business's timezone, Monday 00:00 local to the
next Monday 00:00 local. S-16's PDF export renders the same `WeeklyReport`.
"""

import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.orm import Session, load_only

from ridedesk.config.schema import BusinessConfig
from ridedesk.models import (
    Booking,
    BookingSource,
    BookingStatus,
    Business,
    Driver,
    Payment,
    PaymentKind,
)
from ridedesk.payments import booking_total

WEEK = re.compile(r"([0-9]{4})-W([0-9]{2})")
# The years a report can cover. Outside them a week is a typo, not a request.
YEARS = range(2000, 2101)
# The booking form field that names the trip type, one of the config's `trip_types`.
TRIP_TYPE_FIELD = "trip_type"
# Declined and cancelled bookings are not rides, so the report leaves them out.
NOT_RIDES = (BookingStatus.DECLINED, BookingStatus.CANCELLED)


class WeekError(ValueError):
    """The week is not a real ISO week written as YYYY-Www."""


def parse_week(text: str) -> date:
    """The Monday of an ISO week written as YYYY-Www. Raises WeekError."""
    match = WEEK.fullmatch(text)
    if match is None:
        raise WeekError("use an ISO week such as 2026-W49")
    year = int(match[1])
    if year not in YEARS:
        raise WeekError(f"the year must be from {YEARS.start} to {YEARS.stop - 1}")
    try:
        return date.fromisocalendar(year, int(match[2]), 1)
    except ValueError as error:
        raise WeekError(f"{text} is not a week of that year") from error


def week_label(monday: date) -> str:
    year, week, _ = monday.isocalendar()
    return f"{year:04d}-W{week:02d}"


def current_week(now: datetime, timezone: str) -> date:
    """The Monday of the week that holds `now` in the business's timezone."""
    today = now.astimezone(ZoneInfo(timezone)).date()
    return today - timedelta(days=today.weekday())


def week_bounds(monday: date, timezone: str) -> tuple[datetime, datetime]:
    """The week as UTC instants, [start, end).

    Each end is local midnight converted on its own date, so a week across a
    DST change is 167 or 169 hours long, not a fixed 168.
    """
    zone = ZoneInfo(timezone)
    start = datetime.combine(monday, time(), zone)
    end = datetime.combine(monday + timedelta(days=7), time(), zone)
    return start.astimezone(UTC), end.astimezone(UTC)


class SourceCount(BaseModel):
    source: BookingSource
    bookings: int


class BookingsSummary(BaseModel):
    total: int
    # Every source, zero included.
    by_source: list[SourceCount]


class Revenue(BaseModel):
    # What the week's bookings are worth at their current price.
    estimated: Decimal
    # Bookings with no price yet, so not in the estimate.
    unpriced_bookings: int


class MethodAmount(BaseModel):
    method: str
    # The method's display name, or its key if the method was removed since.
    name: str
    # Payments less refunds.
    amount: Decimal
    # Refunds given, as a positive figure.
    refunded: Decimal


class Collected(BaseModel):
    total: Decimal
    by_method: list[MethodAmount]


class TripTypeCount(BaseModel):
    # Null for bookings without a trip type.
    key: str | None
    label: str
    bookings: int


class DayCount(BaseModel):
    date: date
    bookings: int


class ResponseTime(BaseModel):
    # Null when no online request received this week has been answered.
    average_seconds: int | None
    answered: int
    unanswered: int


class DriverRides(BaseModel):
    # Null for rides with no driver yet.
    driver_id: uuid.UUID | None
    # Null for the unassigned row.
    name: str | None
    rides: int


class WeeklyReport(BaseModel):
    week: str
    previous_week: str
    next_week: str
    starts_on: date
    ends_on: date
    timezone: str
    currency: str
    # The sections the business's config asks for, in its order.
    metrics: list[str]
    bookings: BookingsSummary
    revenue: Revenue
    collected: Collected
    by_trip_type: list[TripTypeCount]
    # All seven days, Monday first.
    by_day: list[DayCount]
    response_time: ResponseTime
    rides_per_driver: list[DriverRides]


def weekly_report(
    session: Session, business: Business, config: BusinessConfig, monday: date
) -> WeeklyReport:
    """Every number in the report for the week starting on `monday`."""
    start, end = week_bounds(monday, business.timezone)
    rides = (
        Booking.business_id == business.id,
        Booking.pickup_at >= start,
        Booking.pickup_at < end,
        Booking.status.not_in(NOT_RIDES),
    )
    return WeeklyReport(
        week=week_label(monday),
        previous_week=week_label(monday - timedelta(days=7)),
        next_week=week_label(monday + timedelta(days=7)),
        starts_on=monday,
        ends_on=monday + timedelta(days=6),
        timezone=business.timezone,
        currency=config.pricing.currency,
        metrics=list(config.reports.metrics),
        bookings=_bookings(session, rides),
        revenue=_revenue(session, rides),
        collected=_collected(session, config, business.id, start, end),
        by_trip_type=_by_trip_type(session, config, rides),
        by_day=_by_day(session, business.timezone, monday, rides),
        response_time=_response_time(session, business.id, start, end),
        rides_per_driver=_rides_per_driver(session, rides),
    )


Where = tuple[ColumnElement[bool], ...]


def _bookings(session: Session, rides: Where) -> BookingsSummary:
    query = select(Booking.source, func.count()).where(*rides).group_by(Booking.source)
    counts: dict[str, int] = {source: n for source, n in session.execute(query)}
    return BookingsSummary(
        total=sum(counts.values()),
        by_source=[SourceCount(source=s, bookings=counts.get(s, 0)) for s in BookingSource],
    )


def _revenue(session: Session, rides: Where) -> Revenue:
    # booking_total() decides what a booking is worth (the owner's price over
    # the quote), so the sum runs over the rows rather than a column.
    prices = select(Booking).options(load_only(Booking.owner_price, Booking.quote_total))
    totals = [booking_total(booking) for booking in session.scalars(prices.where(*rides))]
    return Revenue(
        estimated=sum((total for total in totals if total is not None), Decimal("0.00")),
        unpriced_bookings=sum(total is None for total in totals),
    )


def _collected(
    session: Session, config: BusinessConfig, business_id: uuid.UUID, start: datetime, end: datetime
) -> Collected:
    refund = Payment.kind == PaymentKind.REFUND
    amount = func.sum(case((refund, -Payment.amount), else_=Payment.amount))
    refunded = func.coalesce(func.sum(case((refund, Payment.amount))), 0)
    rows = session.execute(
        select(Payment.method, amount, refunded)
        .where(
            Payment.business_id == business_id,
            Payment.created_at >= start,
            Payment.created_at < end,
            # Amounts in another currency cannot be added to these.
            Payment.currency == config.pricing.currency,
        )
        .group_by(Payment.method)
        .order_by(amount.desc(), Payment.method)
    )
    names = {method.key: method.display_name for method in config.payment_methods}
    by_method = [
        MethodAmount(
            method=method,
            name=names.get(method, method),
            amount=total,
            refunded=Decimal(given).quantize(Decimal("0.01")),
        )
        for method, total, given in rows
    ]
    return Collected(
        total=sum((row.amount for row in by_method), Decimal("0.00")), by_method=by_method
    )


def _by_trip_type(session: Session, config: BusinessConfig, rides: Where) -> list[TripTypeCount]:
    trip_type = Booking.fields[TRIP_TYPE_FIELD].astext
    count = func.count()
    rows = session.execute(
        select(trip_type, count)
        .where(*rides)
        .group_by(trip_type)
        .order_by(count.desc(), trip_type.nulls_last())
    )
    labels = {trip.key: trip.label for trip in config.trip_types}
    return [
        TripTypeCount(
            key=key, label="Not set" if key is None else labels.get(key, key), bookings=bookings
        )
        for key, bookings in rows
    ]


def _by_day(session: Session, timezone: str, monday: date, rides: Where) -> list[DayCount]:
    local_day = func.date(func.timezone(timezone, Booking.pickup_at))
    query = select(local_day, func.count()).where(*rides).group_by(local_day)
    counts: dict[date, int] = {day: n for day, n in session.execute(query)}
    days = [monday + timedelta(days=offset) for offset in range(7)]
    return [DayCount(date=day, bookings=counts.get(day, 0)) for day in days]


def _response_time(
    session: Session, business_id: uuid.UUID, start: datetime, end: datetime
) -> ResponseTime:
    waited = func.extract("epoch", Booking.first_response_at - Booking.created_at)
    answered, received, average = session.execute(
        select(func.count(Booking.first_response_at), func.count(), func.avg(waited)).where(
            Booking.business_id == business_id,
            Booking.source == BookingSource.ONLINE,
            Booking.created_at >= start,
            Booking.created_at < end,
        )
    ).one()
    return ResponseTime(
        average_seconds=None if average is None else round(average),
        answered=answered,
        unanswered=received - answered,
    )


def _rides_per_driver(session: Session, rides: Where) -> list[DriverRides]:
    # The foreign key ties a booking's driver to its own business, so the join
    # on (id, business_id) can only ever find this business's driver.
    count = func.count()
    rows = session.execute(
        select(Booking.driver_id, Driver.name, count)
        .outerjoin(
            Driver, (Driver.id == Booking.driver_id) & (Driver.business_id == Booking.business_id)
        )
        .where(*rides)
        .group_by(Booking.driver_id, Driver.name)
        .order_by(Booking.driver_id.is_(None), count.desc(), Driver.name, Booking.driver_id)
    )
    return [DriverRides(driver_id=driver, name=name, rides=rides) for driver, name, rides in rows]
