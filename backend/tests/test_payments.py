"""Payment status rules, manual method instructions and recording payments."""

import contextlib
import threading
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import stripe
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ridedesk import payments as payments_module
from ridedesk.adapters.manual import PaymentDue, StandardManualMethod
from ridedesk.adapters.payments import MockPayments, PaymentLink, StripePayments
from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig, PaymentMethod
from ridedesk.models import Booking, BookingStatus, Payment, PaymentKind
from ridedesk.payments import (
    PaymentError,
    PaymentStatus,
    booking_number,
    booking_payments,
    booking_total,
    deposit_due,
    net_paid,
    payment_instructions,
    payment_status,
    record_payment,
    record_provider_payment,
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


TOTAL, DEPOSIT = Decimal("120"), Decimal("30")


@pytest.mark.parametrize(
    ("rows", "total", "deposit", "expected"),
    [
        ([], TOTAL, DEPOSIT, PaymentStatus.UNPAID),
        # Below the configured deposit is only a part payment.
        ([paid("29.99")], TOTAL, DEPOSIT, PaymentStatus.PART_PAID),
        ([paid("30")], TOTAL, DEPOSIT, PaymentStatus.DEPOSIT_PAID),
        ([paid("30"), paid("90")], TOTAL, DEPOSIT, PaymentStatus.PAID_IN_FULL),
        # A tip on top still counts as paid in full.
        ([paid("150")], TOTAL, DEPOSIT, PaymentStatus.PAID_IN_FULL),
        ([paid("120"), refunded("20")], TOTAL, DEPOSIT, PaymentStatus.DEPOSIT_PAID),
        ([paid("120"), refunded("100")], TOTAL, DEPOSIT, PaymentStatus.PART_PAID),
        ([paid("120"), refunded("120")], TOTAL, DEPOSIT, PaymentStatus.REFUNDED),
        ([paid("30"), refunded("30"), paid("120")], TOTAL, DEPOSIT, PaymentStatus.PAID_IN_FULL),
        # With no deposit configured, anything short of the total is a part payment.
        ([paid("100")], TOTAL, None, PaymentStatus.PART_PAID),
        # With no price yet, money in can only be a part payment.
        ([paid("50")], None, None, PaymentStatus.PART_PAID),
        ([], None, None, PaymentStatus.UNPAID),
    ],
)
def test_the_status_follows_net_paid_against_the_total_and_deposit(
    rows: list[Payment], total: Decimal | None, deposit: Decimal | None, expected: PaymentStatus
) -> None:
    assert payment_status(rows, total, deposit) == expected


@pytest.mark.parametrize(
    ("enabled", "total", "expected"),
    [
        # The largest deposit among the methods offered: Zelle's 25%.
        ({"zelle", "cash"}, Decimal("120.00"), Decimal("30.00")),
        # Zelle is off, so nothing offered asks for a deposit.
        ({"cash", "cash_app"}, Decimal("120.00"), None),
        ({"zelle"}, None, None),
    ],
)
def test_the_deposit_is_the_largest_one_an_offered_method_asks_for(
    car_service: BusinessConfig, enabled: set[str], total: Decimal | None, expected: Decimal | None
) -> None:
    methods = [
        m.model_copy(update={"enabled": m.key in enabled}) for m in car_service.payment_methods
    ]
    config = car_service.model_copy(update={"payment_methods": methods})

    assert deposit_due(config, total) == expected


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

    # Card is online: without a provider (a preview) it says a link comes when sent.
    assert names == ["Payment reference", "Venmo", "Check", "Card"]


def test_no_enabled_manual_method_gives_no_payment_text(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    methods = [m.model_copy(update={"enabled": False}) for m in car_service.payment_methods]

    text = payment_instructions(
        car_service.model_copy(update={"payment_methods": methods}), booking
    )

    assert text == ""


# ---- online payment links in the confirmation (S-13.AC-1) ----


class RecordingPayments(MockPayments):
    """The mock provider, keeping each link request so a test can read it."""

    def __init__(self) -> None:
        self.requests: list[tuple[Decimal, str, str, dict[str, str]]] = []

    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        self.requests.append((amount, currency, reference, dict(metadata or {})))
        return super().create_link(amount, currency, reference, metadata=metadata)


class DownPayments:
    def deactivate_link(self, provider_reference: str) -> None:
        raise ConnectionError("stripe is down")

    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        raise ConnectionError("stripe is down")


def with_card(config: BusinessConfig, **changes: object) -> BusinessConfig:
    """The config with only cash and the online card method turned on."""
    methods = [
        m.model_copy(
            update={"enabled": m.key in {"cash", "card"}, **(changes if m.key == "card" else {})}
        )
        for m in config.payment_methods
    ]
    return config.model_copy(update={"payment_methods": methods})


def test_an_enabled_online_method_adds_a_link_for_the_full_total(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")
    payments = RecordingPayments()

    lines = payment_instructions(with_card(car_service), booking, payments).splitlines()

    [(amount, currency, reference, metadata)] = payments.requests
    assert (amount, currency, reference) == (Decimal("120.00"), "USD", booking_number(booking))
    assert metadata == {
        "business_id": str(booking.business_id),
        "booking_id": str(booking.id),
        "method": "card",
        "amount": "120.00",
        "currency": "USD",
    }
    assert lines[1] == "Cash: Pay your driver at the end of the ride."
    assert lines[2].startswith(
        "Card: Pay securely online with the link in your confirmation. "
        "Pay USD 120.00 at https://pay.example.test/mock-pay-"
    )


def test_the_link_charges_the_owners_price_when_he_set_one(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")
    booking.owner_price = Decimal("95.00")
    session.commit()
    payments = RecordingPayments()

    card = payment_instructions(with_card(car_service), booking, payments).splitlines()[-1]

    [(amount, _, _, metadata)] = payments.requests
    assert amount == Decimal("95.00")
    assert metadata["amount"] == "95.00"
    assert "Pay USD 95.00 at https://" in card


def test_the_link_charges_the_one_deposit_rule_so_paying_it_is_deposit_paid(
    session: Session, car_service: BusinessConfig
) -> None:
    # Zelle asks 25% and card 10%: the deposit that holds the ride is the
    # larger, and the card link charges exactly that.
    booking = make_booking(session, CUSTOMER, total="120.00")
    payments = RecordingPayments()
    methods = [
        m.model_copy(
            update={
                "enabled": m.key in {"zelle", "card"},
                "deposit_percent": Decimal(10) if m.key == "card" else m.deposit_percent,
            }
        )
        for m in car_service.payment_methods
    ]
    config = car_service.model_copy(update={"payment_methods": methods})

    card = payment_instructions(config, booking, payments).splitlines()[-1]

    [(amount, _, _, metadata)] = payments.requests
    deposit = deposit_due(config, booking_total(booking))
    assert amount == deposit == Decimal("30.00")
    assert metadata["amount"] == "30.00"
    assert "Pay the deposit, USD 30.00, at https://" in card
    assert record_provider_payment(
        session,
        config,
        booking,
        method="card",
        amount=amount,
        idempotency_key="stripe:checkout:cs_test_deposit",
        note="",
    )
    rows = booking_payments(session, booking)
    assert payment_status(rows, booking_total(booking), deposit) == PaymentStatus.DEPOSIT_PAID


def test_no_link_without_a_price_or_when_turned_off(
    session: Session, car_service: BusinessConfig
) -> None:
    unpriced = make_booking(session, CUSTOMER, total=None)
    priced = make_booking(session, CUSTOMER, total="120.00")
    payments = RecordingPayments()

    no_price = payment_instructions(with_card(car_service), unpriced, payments)
    card_off = payment_instructions(car_service, priced, payments)

    assert payments.requests == []
    for text in (no_price, card_off):
        assert "Card:" not in text
        assert "Cash:" in text


def test_a_preview_says_a_card_link_is_added_when_sent_and_creates_none(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")

    lines = payment_instructions(with_card(car_service), booking).splitlines()

    assert lines[-1] == "Card: a payment link is added when sent."


def test_a_provider_failure_leaves_the_link_out_and_keeps_the_rest(
    session: Session, car_service: BusinessConfig, caplog: pytest.LogCaptureFixture
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")

    text = payment_instructions(with_card(car_service), booking, DownPayments())

    assert [line.split(":")[0] for line in text.splitlines()] == ["Payment reference", "Cash"]
    assert "ConnectionError" in caplog.text


def test_a_stripe_timeout_leaves_the_card_line_out_and_the_rest_intact(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")

    def timed_out(params: dict[str, object]) -> object:
        raise stripe.APIConnectionError("Request timed out")  # type: ignore[no-untyped-call]

    client: Any = SimpleNamespace(
        v1=SimpleNamespace(payment_links=SimpleNamespace(create=timed_out))
    )
    text = payment_instructions(with_card(car_service), booking, StripePayments(client))

    assert text.splitlines() == [
        f"Payment reference: {booking_number(booking)} (put it in the memo or note)",
        "Cash: Pay your driver at the end of the ride.",
    ]


# ---- recording payments (S-12.AC-3) ----


def test_recorded_payments_move_the_booking_through_every_status(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")

    def status() -> PaymentStatus:
        total = booking_total(booking)
        rows = booking_payments(session, booking)
        return payment_status(rows, total, deposit_due(car_service, total))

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


# ---- currency and idempotency (review) ----


def record(
    session: Session, config: BusinessConfig, booking: Booking, **changes: object
) -> Payment:
    values: dict[str, Any] = {"kind": PaymentKind.PAYMENT, "method": "cash", "amount": Decimal(10)}
    return record_payment(session, config, booking, **{**values, **changes})


def test_a_payment_is_stored_in_the_business_currency(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    pricing = car_service.pricing.model_copy(update={"currency": "CAD"})

    payment = record(session, car_service.model_copy(update={"pricing": pricing}), booking)

    assert payment.currency == "CAD"


def test_a_repeated_key_returns_the_first_payment_and_stores_nothing_new(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)

    first = record(session, car_service, booking, idempotency_key="k-1")
    again = record(session, car_service, booking, idempotency_key="k-1", amount=Decimal(99))

    assert again.id == first.id
    assert again.amount == Decimal(10)
    assert len(booking_payments(session, booking)) == 1


def test_a_retried_full_refund_returns_the_refund_instead_of_refusing(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER)
    record(session, car_service, booking)
    refund = record(session, car_service, booking, kind=PaymentKind.REFUND, idempotency_key="r")

    again = record(session, car_service, booking, kind=PaymentKind.REFUND, idempotency_key="r")

    assert again.id == refund.id
    assert net_paid(booking_payments(session, booking)) == Decimal("0.00")


def test_a_key_racing_past_the_lookup_still_records_once(
    session: Session, car_service: BusinessConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    booking = make_booking(session, CUSTOMER)
    first = record(session, car_service, booking, idempotency_key="k-race")
    # As if a second request checked before the first was committed.
    real = payments_module.payment_with_key
    calls: list[str] = []

    def missed_once(session: Session, booking: Booking, key: str) -> Payment | None:
        calls.append(key)
        return None if len(calls) == 1 else real(session, booking, key)

    monkeypatch.setattr(payments_module, "payment_with_key", missed_once)

    again = record(session, car_service, booking, idempotency_key="k-race")

    assert again.id == first.id
    assert len(booking_payments(session, booking)) == 1


def test_keys_are_per_business(session: Session, car_service: BusinessConfig) -> None:
    mine, theirs = make_booking(session, CUSTOMER), make_booking(session, CUSTOMER)

    a = record(session, car_service, mine, idempotency_key="same")
    b = record(session, car_service, theirs, idempotency_key="same")

    assert a.id != b.id


def test_a_key_reused_for_another_booking_of_the_business_is_refused(
    session: Session, car_service: BusinessConfig
) -> None:
    first = make_booking(session, CUSTOMER)
    second = Booking(
        business_id=first.business_id,
        source="online",
        status=first.status,
        pickup_at=first.pickup_at,
        ride_ends_at=first.ride_ends_at,
        fields=first.fields,
        quote=None,
        quote_total=None,
        flags=[],
    )
    session.add(second)
    session.commit()
    record(session, car_service, first, idempotency_key="k")

    with pytest.raises(PaymentError, match="another booking") as error:
        record(session, car_service, second, idempotency_key="k")

    assert error.value.field == "idempotency_key"


def test_an_automatic_method_is_not_marked_paid_by_hand(
    session: Session, car_service: BusinessConfig
) -> None:
    # Card payments are recorded by the provider (S-13), not by the owner.
    booking = make_booking(session, CUSTOMER)

    with pytest.raises(PaymentError, match="'card' is not a manual payment method") as error:
        record(session, car_service, booking, method="card")

    assert error.value.field == "method"


@pytest.mark.parametrize("status", [BookingStatus.DECLINED, BookingStatus.CANCELLED])
def test_a_declined_or_cancelled_booking_takes_refunds_but_no_new_payments(
    session: Session, car_service: BusinessConfig, status: BookingStatus
) -> None:
    booking = make_booking(session, CUSTOMER)
    record(session, car_service, booking, amount=Decimal(30))
    booking.status = status
    session.commit()

    with pytest.raises(PaymentError, match=f"the booking is {status}") as error:
        record(session, car_service, booking)
    refund = record(session, car_service, booking, kind=PaymentKind.REFUND, amount=Decimal(30))

    assert error.value.field == "kind"
    assert refund.kind == PaymentKind.REFUND


def test_two_refunds_at_once_cannot_both_pass_the_paid_check(
    database_url: str, car_service: BusinessConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine(database_url)
    with Session(engine) as setup:
        booking = make_booking(setup, CUSTOMER)
        record(setup, car_service, booking, amount=Decimal(100))
        booking_id = booking.id
    # Each thread reads what is paid, then waits for the other to read too. With
    # the row lock the second cannot read until the first commits, so the first
    # waits out the barrier and carries on; without it both read 100 and both refund.
    barrier = threading.Barrier(2)
    real = payments_module.booking_payments

    def read_then_wait(session: Session, booking: Booking) -> list[Payment]:
        rows = real(session, booking)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=2)
        return rows

    monkeypatch.setattr(payments_module, "booking_payments", read_then_wait)

    def refund() -> str:
        with Session(engine) as session:
            mine = session.get_one(Booking, booking_id)
            try:
                record(session, car_service, mine, kind=PaymentKind.REFUND, amount=Decimal(100))
            except PaymentError:
                return "refused"
            return "refunded"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(lambda _: refund(), range(2)))

    with Session(engine) as check:
        rows = real(check, check.get_one(Booking, booking_id))
    engine.dispose()
    assert outcomes == ["refunded", "refused"]
    assert net_paid(rows) == Decimal("0.00")


# ---- payments a provider reported (S-13.AC-2) ----


def record_card(session: Session, config: BusinessConfig, booking: Booking, event_id: str) -> bool:
    return record_provider_payment(
        session,
        with_card(config),
        booking,
        method="card",
        amount=Decimal("120.00"),
        idempotency_key=f"stripe:{event_id}",
        note="Stripe checkout cs_test_1",
    )


def test_a_provider_event_is_recorded_once(session: Session, car_service: BusinessConfig) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")

    assert record_card(session, car_service, booking, "evt_test_once") is True
    assert record_card(session, car_service, booking, "evt_test_once") is False

    [row] = booking_payments(session, booking)
    assert (row.method, row.amount, row.currency, row.idempotency_key) == (
        "card",
        Decimal("120.00"),
        "USD",
        "stripe:evt_test_once",
    )
    assert payment_status([row], booking_total(booking)) == PaymentStatus.PAID_IN_FULL


def test_the_database_refuses_a_second_row_for_one_provider_event(session: Session) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")
    for _ in range(2):
        session.add(
            Payment(
                business_id=booking.business_id,
                booking_id=booking.id,
                kind=PaymentKind.PAYMENT,
                method="card",
                amount=Decimal(10),
                currency="USD",
                idempotency_key="stripe:evt_test_twice",
            )
        )

    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    stored = session.scalars(
        select(Payment).where(Payment.idempotency_key == "stripe:evt_test_twice")
    )
    assert list(stored) == []


def test_a_racing_duplicate_meets_the_unique_key_and_is_stored_once(
    session: Session, car_service: BusinessConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")
    assert record_card(session, car_service, booking, "evt_test_race") is True
    # The other delivery looked before this one committed, so its check saw nothing.
    real = payments_module.payment_with_key
    looks: list[str] = []

    def payment_with_key(session: Session, booking: Booking, key: str) -> Payment | None:
        looks.append(key)
        return None if len(looks) == 1 else real(session, booking, key)

    monkeypatch.setattr(payments_module, "payment_with_key", payment_with_key)

    lost = record_card(session, car_service, booking, "evt_test_race")

    assert lost is False  # the losing delivery answers "already recorded"
    assert len(looks) == 2  # looked, met the unique key, looked again
    assert len(booking_payments(session, booking)) == 1


def test_the_owner_can_record_a_refund_against_a_card_payment(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")
    card = with_card(car_service)
    assert record_card(session, car_service, booking, "evt_test_refund") is True

    record_payment(
        session, card, booking, kind=PaymentKind.REFUND, method="card", amount=Decimal(20)
    )

    assert net_paid(booking_payments(session, booking)) == Decimal("100.00")


def test_an_online_payment_needs_an_online_method_and_mark_paid_still_refuses_one(
    session: Session, car_service: BusinessConfig
) -> None:
    booking = make_booking(session, CUSTOMER, total="120.00")
    card = with_card(car_service)

    with pytest.raises(PaymentError, match="not a manual payment method"):
        record_payment(
            session, card, booking, kind=PaymentKind.PAYMENT, method="card", amount=Decimal(10)
        )
    with pytest.raises(PaymentError, match="not a automatic payment method"):
        record_provider_payment(
            session,
            card,
            booking,
            method="cash",
            amount=Decimal(10),
            idempotency_key="stripe:evt_test_cash",
            note="",
        )
    assert booking_payments(session, booking) == []


def test_an_online_methods_deposit_counts_toward_deposit_paid(car_service: BusinessConfig) -> None:
    only_card = car_service.model_copy(
        update={
            "payment_methods": [
                m.model_copy(update={"enabled": m.key == "card", "deposit_percent": Decimal(25)})
                for m in car_service.payment_methods
            ]
        }
    )

    assert deposit_due(only_card, Decimal("120.00")) == Decimal("30.00")
