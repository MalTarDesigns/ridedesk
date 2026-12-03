"""Payment tracking: what a booking owes, what was paid, and its payment status.

The owner records manual payments (Zelle, cash, ...) and refunds as `payments`
rows. The status is worked out from those rows and the booking total each time
it is read, so it can never drift from what was recorded.
"""

from collections.abc import Iterable
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ridedesk.adapters.payments import PaymentDue, manual_method
from ridedesk.config.schema import BusinessConfig
from ridedesk.models import Booking, BookingStatus, Payment, PaymentKind


class PaymentStatus(StrEnum):
    UNPAID = "unpaid"
    PART_PAID = "part_paid"  # some paid, less than the deposit (or no deposit or price)
    DEPOSIT_PAID = "deposit_paid"  # at least the deposit, less than the total
    PAID_IN_FULL = "paid_in_full"
    REFUNDED = "refunded"  # paid, then given back in full


# A booking that will not happen takes no new payments, only refunds.
CLOSED = frozenset({BookingStatus.DECLINED, BookingStatus.CANCELLED})


class PaymentError(ValueError):
    """A payment the owner cannot record, with the request field at fault."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        super().__init__(message)


def booking_number(booking: Booking) -> str:
    """A short reference for the customer to quote, from the booking id."""
    return booking.id.hex[:8].upper()


def booking_total(booking: Booking) -> Decimal | None:
    """What the booking costs, or None while it has no price.

    The owner's own price wins over the quote, as everywhere else.
    """
    return booking.owner_price if booking.owner_price is not None else booking.quote_total


def net_paid(payments: Iterable[Payment]) -> Decimal:
    """Payments received, less refunds given."""
    total = Decimal("0.00")
    for payment in payments:
        total += -payment.amount if payment.kind == PaymentKind.REFUND else payment.amount
    return total


def refunded_total(payments: Iterable[Payment]) -> Decimal:
    """Everything given back."""
    return sum((p.amount for p in payments if p.kind == PaymentKind.REFUND), start=Decimal("0.00"))


def deposit_due(config: BusinessConfig, total: Decimal | None) -> Decimal | None:
    """The deposit that holds a ride, or None when no offered method asks for one.

    Each method has its own deposit percent, and the customer may pay by any
    method offered, so the largest percent among the enabled manual methods is
    the one that counts.
    """
    percents = [
        m.deposit_percent for m in config.payment_methods if m.enabled and m.kind == "manual"
    ]
    due = PaymentDue(reference="", currency=config.pricing.currency, total=total)
    return due.deposit(max(percents, default=Decimal(0)))


def payment_status(
    payments: Iterable[Payment], total: Decimal | None, deposit: Decimal | None = None
) -> PaymentStatus:
    rows = list(payments)
    paid = net_paid(rows)
    if paid <= 0:
        refunded = any(row.kind == PaymentKind.REFUND for row in rows)
        return PaymentStatus.REFUNDED if refunded else PaymentStatus.UNPAID
    if total is not None and paid >= total:
        return PaymentStatus.PAID_IN_FULL
    if deposit is not None and paid >= deposit:
        return PaymentStatus.DEPOSIT_PAID
    return PaymentStatus.PART_PAID


def booking_payments(session: Session, booking: Booking) -> list[Payment]:
    """The booking's payments and refunds, newest first."""
    rows = session.scalars(
        select(Payment)
        .where(Payment.business_id == booking.business_id, Payment.booking_id == booking.id)
        .order_by(Payment.created_at.desc(), Payment.id)
    )
    return list(rows)


def payment_with_key(session: Session, booking: Booking, key: str) -> Payment | None:
    """The business's payment already recorded under this idempotency key, if any."""
    return session.scalars(
        select(Payment).where(
            Payment.business_id == booking.business_id, Payment.idempotency_key == key
        )
    ).one_or_none()


def _replay(payment: Payment, booking: Booking) -> Payment:
    if payment.booking_id != booking.id:
        raise PaymentError("idempotency_key", "this key was already used for another booking")
    return payment


def record_payment(
    session: Session,
    config: BusinessConfig,
    booking: Booking,
    *,
    kind: PaymentKind,
    method: str,
    amount: Decimal,
    note: str | None = None,
    idempotency_key: str | None = None,
) -> Payment:
    """Store one payment or refund against the booking, then commit.

    The method must be a manual one the business has configured (on or off: a
    method turned off since may still have been used). A declined or cancelled
    booking takes refunds only. A refund may not exceed what
    is currently paid, so net paid never goes below zero.

    With an idempotency key, a repeat returns the payment first recorded under
    it, unchanged, so a retried request is recorded once.
    """
    if idempotency_key is not None:
        existing = payment_with_key(session, booking, idempotency_key)
        if existing is not None:
            return _replay(existing, booking)
    if kind == PaymentKind.PAYMENT and booking.status in CLOSED:
        raise PaymentError("kind", f"the booking is {booking.status}: record a refund instead")
    methods = {m.key: m for m in config.payment_methods}
    if method not in methods:
        raise PaymentError("method", f"{method!r} is not one of this business's payment methods")
    if methods[method].kind != "manual":
        # Online payments are recorded by their provider (S-13), not by hand.
        raise PaymentError("method", f"{method!r} is not a manual payment method")
    if amount <= 0:
        raise PaymentError("amount", "the amount must be more than zero")
    if kind == PaymentKind.REFUND:
        # Lock the booking so two refunds at once cannot both pass the check.
        session.execute(select(Booking.id).where(Booking.id == booking.id).with_for_update())
        paid = net_paid(booking_payments(session, booking))
        if amount > paid:
            raise PaymentError("amount", f"a refund cannot be more than the {paid} paid")
    payment = Payment(
        business_id=booking.business_id,
        booking_id=booking.id,
        kind=kind,
        method=method,
        amount=amount,
        currency=config.pricing.currency,
        note=(note or "").strip() or None,
        idempotency_key=idempotency_key,
    )
    session.add(payment)
    try:
        session.commit()
    except IntegrityError:
        # Another request with the same key committed first: return its row.
        session.rollback()
        if idempotency_key is None:
            raise
        existing = payment_with_key(session, booking, idempotency_key)
        if existing is None:
            raise
        return _replay(existing, booking)
    return payment


def payment_instructions(config: BusinessConfig, booking: Booking) -> str:
    """How to pay, for the confirmation: the memo reference, then one line per method.

    Lists the enabled manual methods, each worded by its adapter. Online
    payment links arrive with Stripe (S-13). Empty when no method is on.
    """
    due = PaymentDue(
        reference=booking_number(booking),
        currency=config.pricing.currency,
        total=booking_total(booking),
    )
    lines = [
        manual_method(method.key).instructions(method, due)
        for method in config.payment_methods
        if method.enabled and method.kind == "manual"
    ]
    if not lines:
        return ""
    return "\n".join([f"Payment reference: {due.reference} (put it in the memo or note)", *lines])
