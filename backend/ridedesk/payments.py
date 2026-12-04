"""Payment tracking: what a booking owes, what was paid, and its payment status.

The owner records manual payments (Zelle, cash, ...) and refunds as `payments`
rows. The status is worked out from those rows and the booking total each time
it is read, so it can never drift from what was recorded.
"""

import logging
import uuid
from collections.abc import Iterable, Mapping
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ridedesk.adapters.manual import PaymentDue, manual_method
from ridedesk.adapters.payments import PaymentLink, PaymentProvider
from ridedesk.config.schema import BusinessConfig, PaymentMethod
from ridedesk.flags import Flag
from ridedesk.models import Booking, BookingStatus, OnlinePaymentLink, Payment, PaymentKind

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
) -> Payment:
    """Store one payment or refund the owner recorded, then commit.

    See `record_payment_once` for the rules. A repeat under the same
    idempotency key returns the payment first recorded under it, unchanged.
    """
    payment, _ = record_payment_once(
        session,
        config,
        booking,
        kind=kind,
        method=method,
        amount=amount,
        note=note,
        idempotency_key=idempotency_key,
    )
    return payment


def record_payment_once(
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
) -> tuple[Payment, bool]:
    """Store one payment or refund against the booking and commit, reporting whether it did.

    Returns the payment and True when this call inserted it, or the payment
    first recorded under the idempotency key and False, including when another
    request with the same key committed first.

    The method must be one the business has configured (on or off: a method
    turned off since may still have been used). The owner records payments by
    manual methods, and refunds by any method, a card payment included.
    `online=True` is only for what a provider's webhook reports
    (`record_provider_payment`), which must use an online (`automatic`) method.
    A declined or cancelled booking takes refunds only. A refund may not exceed
    what is currently paid, so net paid never goes below zero.
    """
    if idempotency_key is not None:
        existing = payment_with_key(session, booking, idempotency_key)
        if existing is not None:
            return _replay(existing, booking), False
    if kind == PaymentKind.PAYMENT and booking.status in CLOSED:
        raise PaymentError("kind", f"the booking is {booking.status}: record a refund instead")
    methods = {m.key: m for m in config.payment_methods}
    if method not in methods:
        raise PaymentError("method", f"{method!r} is not one of this business's payment methods")
    if online:
        allowed = {"automatic"}
    elif kind == PaymentKind.PAYMENT:
        # Online payments are recorded by their provider's webhook, not by hand.
        allowed = {"manual"}
    else:
        allowed = {"manual", "automatic"}
    if methods[method].kind not in allowed:
        wanted = " or ".join(sorted(allowed))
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
        return _replay(existing, booking), False
    return payment, True


def record_provider_payment(
    session: Session,
    config: BusinessConfig,
    booking: Booking,
    *,
    method: str,
    amount: Decimal,
    idempotency_key: str,
    note: str,
    kind: PaymentKind = PaymentKind.PAYMENT,
) -> bool:
    """Store a payment or refund a provider's webhook reported, once per key.

    The key names what the provider reported (`stripe:checkout:<session id>`,
    `stripe:refund:<refund id>`). False when it was already recorded, by an
    earlier delivery or by one racing this one, so a replay changes nothing.
    Raises PaymentError like `record_payment`.
    """
    _, inserted = record_payment_once(
        session,
        config,
        booking,
        kind=kind,
        method=method,
        amount=amount,
        note=note,
        idempotency_key=idempotency_key,
        online=True,
    )
    return inserted


def flag_booking(booking: Booking, flag: Flag) -> None:
    """Add a flag the owner sees on the booking, once. The caller commits."""
    entry = flag.model_dump()
    if entry not in booking.flags:
        # A new list, so SQLAlchemy sees the JSON column change.
        booking.flags = [*booking.flags, entry]


class LinkLog:
    """A payments provider that keeps a row for each link it makes.

    `_send` renders through one, then stores `rows` with the message, so every
    link a customer was sent can be found again (to deactivate it, or to check
    a payment against it).
    """

    def __init__(self, provider: PaymentProvider) -> None:
        self._provider = provider
        self.rows: list[OnlinePaymentLink] = []

    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        link = self._provider.create_link(amount, currency, reference, metadata=metadata)
        meta = metadata or {}
        self.rows.append(
            OnlinePaymentLink(
                business_id=uuid.UUID(meta[LINK_BUSINESS_ID]),
                booking_id=uuid.UUID(meta[LINK_BOOKING_ID]),
                method=meta[LINK_METHOD],
                provider_reference=link.provider_reference,
                amount=link.amount,
                currency=link.currency,
            )
        )
        return link

    def deactivate_link(self, provider_reference: str) -> None:
        self._provider.deactivate_link(provider_reference)


def deactivate_links(
    session: Session,
    payments: PaymentProvider,
    *,
    business_id: uuid.UUID,
    booking_id: uuid.UUID | None = None,
    method: str | None = None,
    message_id: uuid.UUID | None = None,
) -> None:
    """Turn off the business's active links, for one booking, method or message. The caller commits.

    A link the provider could not turn off stays active and is logged, so a
    later call tries it again.
    """
    query = select(OnlinePaymentLink).where(
        OnlinePaymentLink.business_id == business_id, OnlinePaymentLink.active.is_(True)
    )
    if booking_id is not None:
        query = query.where(OnlinePaymentLink.booking_id == booking_id)
    if method is not None:
        query = query.where(OnlinePaymentLink.method == method)
    if message_id is not None:
        query = query.where(OnlinePaymentLink.message_id == message_id)
    for link in session.scalars(query):
        try:
            payments.deactivate_link(link.provider_reference)
        except Exception as error:
            logger.warning("deactivating payment link %s failed: %s", link.id, type(error).__name__)
        else:
            link.active = False


def deactivate_links_of_disabled_methods(
    session: Session, payments: PaymentProvider, config: BusinessConfig, business_id: uuid.UUID
) -> None:
    """Turn off the links of every online method the business has turned off. The caller commits."""
    for method in config.payment_methods:
        if method.kind == "automatic" and not method.enabled:
            deactivate_links(session, payments, business_id=business_id, method=method.key)


def _online_line(
    config: BusinessConfig,
    method: PaymentMethod,
    due: PaymentDue,
    booking: Booking,
    payments: PaymentProvider,
) -> str | None:
    """The line for an online method, with a fresh link for the deposit or the total.

    The link charges the one deposit that holds the ride (`deposit_due`), so
    paying it puts the booking at `deposit_paid`, or the total when no method
    asks for a deposit. None while the booking has no price, or when the
    provider fails: the confirmation still goes out with the manual methods,
    and the failure is logged.
    """
    if due.total is None:
        return None
    deposit = deposit_due(config, due.total)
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
    what = f"the deposit, {due.currency} {amount}," if deposit else f"{due.currency} {amount}"
    return f"{method.display_name}: {method.instructions.strip()} Pay {what} at {link.url}"


def payment_instructions(
    config: BusinessConfig, booking: Booking, payments: PaymentProvider | None = None
) -> str:
    """How to pay, for the confirmation: the memo reference, then one line per method.

    Lists the enabled manual methods, each worded by its adapter. With a
    payments provider, each enabled online (`automatic`) method also gets a
    payment link. Without one (a preview), no link is created and the line
    says one is added when the message is sent. Empty when no method has a line.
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
        elif due.total is None:
            continue  # nothing to charge yet, so no link
        elif payments is None:
            lines.append(f"{method.display_name}: a payment link is added when sent.")
        else:
            line = _online_line(config, method, due, booking, payments)
            if line is not None:
                lines.append(line)
    if not lines:
        return ""
    return "\n".join([f"Payment reference: {due.reference} (put it in the memo or note)", *lines])
