import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ridedesk.db import Base, TenantMixin, TimestampMixin


class BookingSource(StrEnum):
    ONLINE = "online"  # the customer, from the website widget
    PHONE = "phone"  # the owner, entering a call himself


class BookingStatus(StrEnum):
    REQUESTED = "requested"  # waiting for the owner
    CONFIRMED = "confirmed"
    DECLINED = "declined"
    CANCELLED = "cancelled"


# The statuses in which a booking holds its time on the calendar. A request
# waiting for the owner does not; once confirmed it does, until it is declined
# or cancelled. A later status that still means the ride is on belongs here.
HOLDS_CALENDAR: frozenset[BookingStatus] = frozenset({BookingStatus.CONFIRMED})


def _one_of(column: str, values: type[StrEnum]) -> CheckConstraint:
    allowed = ", ".join(f"'{value}'" for value in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=f"{column}_known")


class Booking(TenantMixin, TimestampMixin, Base):
    """One ride request, from either source, with its quote and flags."""

    __tablename__ = "bookings"
    __table_args__ = (
        _one_of("source", BookingSource),
        _one_of("status", BookingStatus),
        # Bookings are read per business by pickup time (calendar, upcoming
        # rides), so one composite index replaces the mixin's plain one.
        Index("ix_bookings_business_id_pickup_at", "business_id", "pickup_at"),
        # The availability check reads only bookings that hold the calendar and
        # end after the window starts: a small index, kept to HOLDS_CALENDAR.
        Index(
            "ix_bookings_calendar_holds",
            "business_id",
            "ride_ends_at",
            postgresql_where=text(
                "status IN (" + ", ".join(f"'{held}'" for held in sorted(HOLDS_CALENDAR)) + ")"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=BookingStatus.REQUESTED)
    pickup_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # End of the ride window the booking holds on the calendar (see availability).
    ride_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The submitted form fields, validated against the business's form.
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The itemised quote, or null when the request lacked what pricing needs.
    quote: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    quote_total: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    flags: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # Assigned later. The drivers table and this column's foreign key arrive in S-7.
    driver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # For response-time reporting: set when the owner first acts, and on approval.
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
