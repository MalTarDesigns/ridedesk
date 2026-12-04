import uuid
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Index, Numeric, String, true
from sqlalchemy.orm import Mapped, mapped_column

from ridedesk.db import Base, TenantMixin, TimestampMixin


class OnlinePaymentLink(TenantMixin, TimestampMixin, Base):
    """A payment link sent to a customer, so it can be turned off and its payment traced.

    One row per link a provider made (a Stripe Payment Link, `plink_...`). The
    webhook checks a completed payment against the row, and records the
    provider's payment id on it, which is how a later refund or dispute finds
    its booking.
    """

    __tablename__ = "payment_links"
    __table_args__ = (
        # Links are read per booking, always inside one business.
        Index("ix_payment_links_business_id_booking_id", "business_id", "booking_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"))
    # The online payment method's key from the config, for example "card".
    method: Mapped[str] = mapped_column(String(64))
    # The provider's id for the link (Stripe's plink_...).
    provider_reference: Mapped[str] = mapped_column(String(255), unique=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    currency: Mapped[str] = mapped_column(String(3))
    # False once deactivated at the provider: the customer can no longer pay it.
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # The provider's id for the payment made through the link (Stripe's pi_...),
    # set when it is paid. Refunds and disputes name it.
    provider_payment_id: Mapped[str | None] = mapped_column(String(255), index=True)
    # The message whose text carries the link (S-14), so that message's links can
    # be turned off alone, for example when the owner skips a reminder. Null for
    # a link whose message was never stored.
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
