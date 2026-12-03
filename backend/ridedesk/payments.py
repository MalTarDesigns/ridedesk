"""Payment tracking: what a booking owes, what was paid, and its payment status.

The owner records manual payments (Zelle, cash, ...) and refunds as `payments`
rows. The status is worked out from those rows and the booking total each time
it is read, so it can never drift from what was recorded.
"""

import logging
from collections.abc import Iterable
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ridedesk.adapters.manual import PaymentDue, manual_method
from ridedesk.adapters.payments import PaymentProvider
from ridedesk.config.schema import BusinessConfig, PaymentMethod
from ridedesk.models import Booking, BookingStatus, Payment, PaymentKind

logger = logging.getLogger(__name__)

# Metadata RideDesk puts on an online payment link. The provider hands it back
# with the payment, and the webhook checks the payment against it.
LINK_BUSINESS_ID = "business_id"
LINK_BOOKING_ID = "booking_id"
LINK_METHOD = "method"
LINK_AMOUNT = "amount"
LINK_CURRENCY = "currency"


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
    method offered (a manual one, or an online link), so the largest percent
    among the enabled methods is the one that counts.
    """
    percents = [m.deposit_percent for m in config.payment_methods if m.enabled]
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
    online: bool = False,
) -> Payment:
    """Store one payment or refund against the booking, then commit.

    The method must be a manual one the business has configured (on or off: a
    method turned off since may still have been used). `online=True` is for a
    payment a provider reported (`record_provider_payment`), which must use an
    online (`automatic`) method instead. A declined or cancelled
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
    wanted = "automatic" if online else "manual"
    if methods[method].kind != wanted:
        # Online payments are recorded by their provider's webhook, not by hand.
        raise PaymentError("method", f"{method!r} is not a {wanted} payment method")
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


def record_provider_payment(
    session: Session,
    config: BusinessConfig,
    booking: Booking,
    *,
    method: str,
    amount: Decimal,
    idempotency_key: str,
    note: str,
) -> bool:
    """Store a payment a provider's webhook reported, once per provider event.

    The key names the event (`stripe:<event id>`). False when it was already
    recorded, so a replayed event changes nothing. Two deliveries racing each
    other both get past that check, and `record_payment` then meets the unique
    key and returns the first row, so the payment is still stored once. Raises
    PaymentError like `record_payment`.
    """
    if payment_with_key(session, booking, idempotency_key) is not None:
        return False
    record_payment(
        session,
        config,
        booking,
        kind=PaymentKind.PAYMENT,
        method=method,
        amount=amount,
        note=note,
        idempotency_key=idempotency_key,
        online=True,
    )
    return True


def _online_line(
    method: PaymentMethod, due: PaymentDue, booking: Booking, payments: PaymentProvider
) -> str | None:
    """The line for an online method, with a fresh link for the deposit or the total.

    None while the booking has no price, or when the provider fails: the
    confirmation still goes out with the manual methods, and the failure is logged.
    """
    if due.total is None:
        return None
    deposit = due.deposit(method.deposit_percent)
    amount = deposit or due.total
    try:
        link = payments.create_link(
            amount,
            due.currency,
            due.reference,
            metadata={
                LINK_BUSINESS_ID: str(booking.business_id),
                LINK_BOOKING_ID: str(booking.id),
                LINK_METHOD: method.key,
                LINK_AMOUNT: str(amount),
                LINK_CURRENCY: due.currency,
            },
        )
    except Exception as error:
        logger.warning("payment link for booking %s failed: %s", booking.id, type(error).__name__)
        return None
    if deposit is not None:
        percent = f"{method.deposit_percent.normalize():f}"
        what = f"the {percent}% deposit, {due.currency} {amount},"
    else:
        what = f"{due.currency} {amount}"
    return f"{method.display_name}: {method.instructions.strip()} Pay {what} at {link.url}"


def payment_instructions(
    config: BusinessConfig, booking: Booking, payments: PaymentProvider | None = None
) -> str:
    """How to pay, for the confirmation: the memo reference, then one line per method.

    Lists the enabled manual methods, each worded by its adapter. With a
    payments provider, each enabled online (`automatic`) method also gets a
    payment link. Without one (a preview), no link is created. Empty when no
    method has a line.
    """
    due = PaymentDue(
        reference=booking_number(booking),
        currency=config.pricing.currency,
        total=booking_total(booking),
    )
    lines: list[str] = []
    for method in config.payment_methods:
        if not method.enabled:
            continue
        if method.kind == "manual":
            lines.append(manual_method(method.key).instructions(method, due))
        elif payments is not None:
            line = _online_line(method, due, booking, payments)
            if line is not None:
                lines.append(line)
    if not lines:
        return ""
    return "\n".join([f"Payment reference: {due.reference} (put it in the memo or note)", *lines])
