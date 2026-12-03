"""Payment status rules, manual method instructions and recording payments."""

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ridedesk.adapters.payments import PaymentDue, StandardManualMethod
from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig, PaymentMethod
from ridedesk.models import Payment, PaymentKind
from ridedesk.payments import (
    PaymentError,
    PaymentStatus,
    booking_number,
    booking_payments,
    booking_total,
    net_paid,
    payment_instructions,
    payment_status,
    record_payment,
)
from tests.test_messages import CUSTOMER, make_booking

VERTICALS = Path(__file__).resolve().parent.parent / "verticals"


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def car_service() -> BusinessConfig:
    return load_vertical("car_service", VERTICALS)


def paid(amount: str) -> Payment:
    return Payment(kind=PaymentKind.PAYMENT, method="cash", amount=Decimal(amount))


def refunded(amount: str) -> Payment:
    return Payment(kind=PaymentKind.REFUND, method="cash", amount=Decimal(amount))


def method(**changes: object) -> PaymentMethod:
    base = {
        "key": "zelle",
        "kind": "manual",
        "display_name": "Zelle",
        "instructions": "Send it by Zelle.",
        "enabled": True,
    }
    return PaymentMethod.model_validate({**base, **changes})


DUE = PaymentDue(reference="AB12CD34", currency="USD", total=Decimal("120.00"))

# ---- status rules ----


@pytest.mark.parametrize(
    ("rows", "total", "expected"),
    [
        ([], Decimal("120"), PaymentStatus.UNPAID),
        ([paid("30")], Decimal("120"), PaymentStatus.DEPOSIT_PAID),
        ([paid("30"), paid("90")], Decimal("120"), PaymentStatus.PAID_IN_FULL),
        # A tip on top still counts as paid in full.
        ([paid("150")], Decimal("120"), PaymentStatus.PAID_IN_FULL),
        ([paid("120"), refunded("20")], Decimal("120"), PaymentStatus.DEPOSIT_PAID),
        ([paid("120"), refunded("120")], Decimal("120"), PaymentStatus.REFUNDED),
        ([paid("30"), refunded("30"), paid("120")], Decimal("120"), PaymentStatus.PAID_IN_FULL),
        # With no price yet, money in can only be a part payment.
        ([paid("50")], None, PaymentStatus.DEPOSIT_PAID),
        ([], None, PaymentStatus.UNPAID),
    ],
)
def test_the_status_follows_net_paid_against_the_total(
    rows: list[Payment], total: Decimal | None, expected: PaymentStatus
) -> None:
    assert payment_status(rows, total) == expected


def test_net_paid_subtracts_refunds() -> None:
    assert net_paid([paid("100.50"), refunded("0.50")]) == Decimal("100.00")


def test_the_booking_total_is_the_quote_total(session: Session) -> None:
    assert booking_total(make_booking(session, CUSTOMER, total="95.00")) == Decimal("95.00")
    assert booking_total(make_booking(session, CUSTOMER, total=None)) is None


@pytest.mark.parametrize("quote", ["95.00", None])
def test_the_owner_price_wins_over_the_quote(session: Session, quote: str | None) -> None:
    booking = make_booking(session, CUSTOMER, total=quote)
    booking.owner_price = Decimal("80.00")

    assert booking_total(booking) == Decimal("80.00")
    assert payment_status([paid("80")], booking_total(booking)) == PaymentStatus.PAID_IN_FULL


# ---- manual method instructions (S-12.AC-1) ----


def test_the_standard_method_words_every_configured_field() -> None:
    line = StandardManualMethod().instructions(
        method(
            handle="pay@example.com",
            qr_image_url="https://example.com/zelle-qr.png",
            deposit_percent="25",
        ),
        DUE,
    )

    assert line == (
        "Zelle: Send it by Zelle. Send to pay@example.com. "
        "Scan to pay: https://example.com/zelle-qr.png "
        "Deposit to hold the ride: USD 30.00 (25%)."
    )


def test_a_method_with_only_instructions_is_one_short_line() -> None:
    assert StandardManualMethod().instructions(method(), DUE) == "Zelle: Send it by Zelle."


def test_the_deposit_rounds_to_the_cent_and_needs_a_total() -> None:
    assert DUE.deposit(Decimal("12.5")) == Decimal("15.00")
    assert PaymentDue("X", "USD", Decimal("99.99")).deposit(Decimal("33")) == Decimal("33.00")
    assert PaymentDue("X", "USD", None).deposit(Decimal("25")) is None
    assert DUE.deposit(Decimal(0)) is None


# ---- the confirmation's payment text (S-12.AC-2) ----


def test_instructions_start_with_the_booking_number_as_the_memo_reference(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")

    lines = payment_instructions(car_service, booking).splitlines()

    assert lines == [
        f"Payment reference: {booking_number(booking)} (put it in the memo or note)",
        "Zelle: Send the total by Zelle with your booking number in the memo. "
        "Send to payments@example.com. Deposit to hold the ride: USD 30.00 (25%).",
        "Cash App: Send the total by Cash App with your booking number in the note. "
        "Send to $ExampleCarService.",
        "Cash: Pay your driver at the end of the ride.",
    ]


def test_turning_a_method_on_or_off_changes_the_list(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    methods = [
        m.model_copy(update={"enabled": m.key in {"venmo", "check", "card"}})
        for m in car_service.payment_methods
    ]
    config = car_service.model_copy(update={"payment_methods": methods})

    names = [line.split(":")[0] for line in payment_instructions(config, booking).splitlines()]

    # Card is automatic: its link comes from Stripe (S-13), not from these lines.
    assert names == ["Payment reference", "Venmo", "Check"]


def test_no_enabled_manual_method_gives_no_payment_text(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    methods = [m.model_copy(update={"enabled": False}) for m in car_service.payment_methods]

    text = payment_instructions(
        car_service.model_copy(update={"payment_methods": methods}), booking
    )

    assert text == ""


# ---- recording payments (S-12.AC-3) ----


def test_recorded_payments_move_the_booking_through_every_status(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")

    def status() -> PaymentStatus:
        return payment_status(booking_payments(session, booking), booking_total(booking))

    assert status() == PaymentStatus.UNPAID
    record_payment(
        session, car_service, booking, kind=PaymentKind.PAYMENT, method="zelle", amount=Decimal(30)
    )
    assert status() == PaymentStatus.DEPOSIT_PAID
    record_payment(
        session, car_service, booking, kind=PaymentKind.PAYMENT, method="cash", amount=Decimal(90)
    )
    assert status() == PaymentStatus.PAID_IN_FULL
    record_payment(
        session,
        car_service,
        booking,
        kind=PaymentKind.REFUND,
        method="zelle",
        amount=Decimal(120),
        note="Ride cancelled",
    )
    assert status() == PaymentStatus.REFUNDED


def test_a_payment_keeps_its_method_amount_and_trimmed_note(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)

    payment = record_payment(
        session,
        car_service,
        booking,
        kind=PaymentKind.PAYMENT,
        method="cash_app",
        amount=Decimal("45.50"),
        note="  paid at pickup  ",
    )

    assert (payment.business_id, payment.booking_id) == (booking.business_id, booking.id)
    assert (payment.kind, payment.method, payment.amount) == (
        "payment",
        "cash_app",
        Decimal("45.50"),
    )
    assert payment.note == "paid at pickup"


def test_a_blank_note_is_stored_as_none(session: Session, car_service: BusinessConfig) -> None:
    booking = make_booking(session, CUSTOMER)

    payment = record_payment(
        session,
        car_service,
        booking,
        kind=PaymentKind.PAYMENT,
        method="cash",
        amount=Decimal(1),
        note="   ",
    )

    assert payment.note is None


def test_a_method_turned_off_since_can_still_be_recorded(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)

    payment = record_payment(
        session, car_service, booking, kind=PaymentKind.PAYMENT, method="venmo", amount=Decimal(5)
    )

    assert payment.method == "venmo"


@pytest.mark.parametrize(
    ("kind", "method_key", "amount", "field", "message"),
    [
        (PaymentKind.PAYMENT, "paypal", "10", "method", "'paypal' is not one of"),
        (PaymentKind.PAYMENT, "cash", "0", "amount", "more than zero"),
        (PaymentKind.REFUND, "cash", "10.01", "amount", "cannot be more than the 10.00 paid"),
    ],
)
def test_a_payment_that_cannot_be_recorded_names_its_field(
    session: Session,
    car_service: BusinessConfig,
    kind: PaymentKind,
    method_key: str,
    amount: str,
    field: str,
    message: str,
) -> None:
    booking = make_booking(session, CUSTOMER)
    record_payment(
        session, car_service, booking, kind=PaymentKind.PAYMENT, method="cash", amount=Decimal(10)
    )

    with pytest.raises(PaymentError, match=message) as error:
        record_payment(
            session, car_service, booking, kind=kind, method=method_key, amount=Decimal(amount)
        )

    assert error.value.field == field
    assert len(booking_payments(session, booking)) == 1


def test_a_qr_image_must_be_served_over_https() -> None:
    with pytest.raises(ValidationError, match="URL scheme should be 'https'"):
        method(qr_image_url="http://example.com/zelle-qr.png")

    assert str(method(qr_image_url="https://example.com/qr.png").qr_image_url) == (
        "https://example.com/qr.png"
    )
