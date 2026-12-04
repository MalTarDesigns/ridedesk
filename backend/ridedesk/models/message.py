import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from ridedesk.db import Base, TenantMixin, TimestampMixin, one_of


class Channel(StrEnum):
    EMAIL = "email"
    SMS = "sms"


class RecipientKind(StrEnum):
    CUSTOMER = "customer"
    DRIVER = "driver"


class MessageStatus(StrEnum):
    PENDING = "pending"  # written, waiting for the owner to approve it (reminders)
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"  # the owner chose not to send it


class Message(TenantMixin, TimestampMixin, Base):
    """One email or SMS sent about a booking, with what went out and the outcome."""

    __tablename__ = "messages"
    __table_args__ = (
        one_of("channel", Channel),
        one_of("recipient_kind", RecipientKind),
        one_of("status", MessageStatus),
        # Messages are read per booking ("what went out for this ride"), always
        # inside one business, so one composite index replaces the mixin's.
        # booking_id leads so the cascade from a deleted booking uses it too.
        Index("ix_messages_booking_id_business_id", "booking_id", "business_id"),
        # A ride gets one reminder at most, however often or concurrently the
        # reminder job runs.
        Index(
            "uq_messages_one_reminder_per_booking",
            "booking_id",
            unique=True,
            postgresql_where=text("type = 'reminder'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(8))
    # An email address or a phone number.
    recipient: Mapped[str] = mapped_column(String(320))
    recipient_kind: Mapped[str] = mapped_column(String(16))
    # The template key, for example "confirmation".
    type: Mapped[str] = mapped_column(String(64))
    # SMS has no subject: its body is the subject and body joined.
    subject: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
