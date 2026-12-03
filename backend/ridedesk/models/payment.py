import uuid
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ridedesk.db import Base, TenantMixin, TimestampMixin, one_of


class PaymentKind(StrEnum):
    PAYMENT = "payment"  # money the business received
    REFUND = "refund"  # money the business gave back


class Payment(TenantMixin, TimestampMixin, Base):
    """One payment or refund the owner recorded against a booking.

    The booking's payment status is worked out from these rows when it is read
    (see `ridedesk.payments`), so there is nothing on the booking to keep in step.
    """

    __tablename__ = "payments"
    __table_args__ = (
        one_of("kind", PaymentKind),
        # A refund is its own row with its own kind, so every amount is positive.
        CheckConstraint("amount > 0", name="amount_positive"),
        # Payments are read per booking, always inside one business, so one
        # composite index replaces the mixin's plain one.
        Index("ix_payments_business_id_booking_id", "business_id", "booking_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16), default=PaymentKind.PAYMENT)
    # The payment method key from the business config, for example "zelle".
    method: Mapped[str] = mapped_column(String(64))
    # In the business currency (`pricing.currency`).
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    note: Mapped[str | None] = mapped_column(Text)
