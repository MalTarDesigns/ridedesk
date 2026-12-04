import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ridedesk.api.deps import ConfigDep, SessionDep, unprocessable
from ridedesk.auth import OwnedBusinessIdDep
from ridedesk.config.schema import BusinessConfig
from ridedesk.models import Booking, PaymentKind
from ridedesk.payments import (
    PaymentError,
    PaymentStatus,
    booking_payments,
    booking_total,
    deposit_due,
    net_paid,
    payment_status,
    record_payment,
    refunded_total,
)

router = APIRouter(tags=["payments"])

Money = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]


class PaymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: PaymentKind = PaymentKind.PAYMENT
    # A payment method key from the business config, for example "zelle".
    method: str = Field(min_length=1, max_length=64)
    amount: Money
    note: str | None = Field(default=None, max_length=500)
    # A new uuid per form submission, sent again on a retry, so a payment whose
    # answer was lost is not recorded twice.
    idempotency_key: uuid.UUID


class PaymentOut(BaseModel):
    id: uuid.UUID
    kind: PaymentKind
    method: str
    # The method's display name, or its key if the method was removed since.
    method_name: str
    amount: Decimal
    currency: str
    note: str | None
    created_at: datetime


class MethodOut(BaseModel):
    """A method the owner can record a payment against."""

    model_config = ConfigDict(from_attributes=True)

    key: str
    display_name: str
    kind: str
    enabled: bool
    instant: bool


class PaymentSummary(BaseModel):
    booking_id: uuid.UUID
    status: PaymentStatus
    currency: str
    # Null while the booking has no price.
    total: Decimal | None
    paid: Decimal
    balance: Decimal | None
    # What holds the ride, or null when no offered method asks for a deposit.
    deposit: Decimal | None
    # Everything given back, and what was paid above the total (null if nothing).
    refunded: Decimal
    credit: Decimal | None
    # Newest first.
    payments: list[PaymentOut]
    # Enabled methods first, in config order.
    methods: list[MethodOut]


def _owned_booking(session: Session, business_id: uuid.UUID, booking_id: uuid.UUID) -> Booking:
    booking = session.get(Booking, booking_id)
    # Scoped by business too, so a booking id from another tenant is simply not found.
    if booking is None or booking.business_id != business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such booking")
    return booking


def _summary(session: Session, config: BusinessConfig, booking: Booking) -> PaymentSummary:
    rows = booking_payments(session, booking)
    total = booking_total(booking)
    paid = net_paid(rows)
    names = {method.key: method.display_name for method in config.payment_methods}
    deposit = deposit_due(config, total)
    return PaymentSummary(
        booking_id=booking.id,
        status=payment_status(rows, total, deposit),
        currency=config.pricing.currency,
        total=total,
        paid=paid,
        balance=None if total is None else max(total - paid, Decimal("0.00")),
        deposit=deposit,
        refunded=refunded_total(rows),
        credit=paid - total if total is not None and paid > total else None,
        payments=[
            PaymentOut(
                id=row.id,
                kind=PaymentKind(row.kind),
                method=row.method,
                method_name=names.get(row.method, row.method),
                amount=row.amount,
                currency=row.currency,
                note=row.note,
                created_at=row.created_at,
            )
            for row in rows
        ],
        methods=[
            MethodOut.model_validate(method)
            for method in sorted(config.payment_methods, key=lambda m: not m.enabled)
            # Online methods are marked paid by their provider, not by the owner.
            if method.kind == "manual"
        ],
    )


_RESPONSES: dict[int | str, dict[str, str]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
    status.HTTP_404_NOT_FOUND: {"description": "No such booking for this owner"},
}
PATH = "/businesses/{business_id}/bookings/{booking_id}/payments"


@router.get(PATH, response_model=PaymentSummary, responses=_RESPONSES)
def get_booking_payments(
    business_id: OwnedBusinessIdDep, booking_id: uuid.UUID, config: ConfigDep, session: SessionDep
) -> PaymentSummary:
    """The booking's payment status, totals, recorded payments and the methods to pick from."""
    return _summary(session, config, _owned_booking(session, business_id, booking_id))


@router.post(
    PATH,
    status_code=status.HTTP_201_CREATED,
    response_model=PaymentSummary,
    responses={
        **_RESPONSES,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "An unknown method, a bad amount, or a refund above what was paid"
        },
    },
)
def mark_paid(
    business_id: OwnedBusinessIdDep,
    booking_id: uuid.UUID,
    body: PaymentCreate,
    config: ConfigDep,
    session: SessionDep,
) -> PaymentSummary:
    """Record a payment received (or a refund given), then return the new summary."""
    booking = _owned_booking(session, business_id, booking_id)
    try:
        record_payment(
            session,
            config,
            booking,
            kind=body.kind,
            method=body.method,
            amount=body.amount,
            note=body.note,
            idempotency_key=str(body.idempotency_key),
        )
    except PaymentError as error:
        raise unprocessable([(("body", error.field), str(error))]) from error
    return _summary(session, config, booking)
