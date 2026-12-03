"""The reminder job: which rides it reminds, approval or auto-send, and never twice."""

import dataclasses
import itertools
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session

from ridedesk.adapters.messages import DisabledEmail, EmailMessage, MockEmail, SendResult
from ridedesk.adapters.registry import Adapters, build_adapters
from ridedesk.config.loader import load_vertical, save_overrides
from ridedesk.models import Booking, BookingStatus, Business, Message, OnlinePaymentLink
from ridedesk.reminders import ReminderRun, create_due_reminders
from tests.factories import minimal_config, suite_settings
from tests.test_messages import CUSTOMER, CountingPayments

VERTICALS = Path(__file__).resolve().parent.parent / "verticals"
TIMEZONE = "America/New_York"

# Every test runs the job at its own time, ten days apart and years ahead of
# any other test's bookings, so a run only ever finds the rides its test made.
_slots = itertools.count()


def fresh_now() -> datetime:
    return datetime(2040, 1, 1, 12, tzinfo=UTC) + timedelta(days=10 * next(_slots))


@pytest.fixture
def engine(database_url: str) -> Iterator[Engine]:
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


@pytest.fixture
def adapters() -> Adapters:
    return build_adapters(suite_settings())


def sent_emails(adapters: Adapters) -> list[EmailMessage]:
    assert isinstance(adapters.email, MockEmail)
    return adapters.email.outbox


def add_business(
    session: Session,
    overrides: dict[str, Any] | None = None,
    vertical: str = "car_service",
    verticals: Path = VERTICALS,
) -> Business:
    business = Business(
        slug=f"rem-{uuid.uuid4().hex[:8]}", name="X", timezone=TIMEZONE, vertical=vertical
    )
    session.add(business)
    session.flush()
    if overrides:
        save_overrides(session, business, overrides, verticals)
    session.commit()
    return business


def add_booking(
    session: Session,
    business: Business,
    pickup_at: datetime,
    *,
    status: BookingStatus = BookingStatus.CONFIRMED,
    **fields: Any,
) -> Booking:
    booking = Booking(
        business_id=business.id,
        source="online",
        status=status,
        pickup_at=pickup_at,
        ride_ends_at=pickup_at + timedelta(hours=1),
        fields={**CUSTOMER, "pickup_at": pickup_at.isoformat(), **fields},
        quote=None,
        quote_total=None,
        flags=[],
    )
    session.add(booking)
    session.commit()
    return booking


def reminders_for(session: Session, booking: Booking) -> list[Message]:
    session.expire_all()
    return list(
        session.scalars(
            select(Message).where(Message.booking_id == booking.id, Message.type == "reminder")
        )
    )


def run_job(session: Session, adapters: Adapters, now: datetime) -> ReminderRun:
    return create_due_reminders(session, adapters, VERTICALS, now)


def test_a_ride_inside_the_window_gets_a_reminder_that_waits_for_approval(
    session: Session, adapters: Adapters
) -> None:
    # 1 June 2039, 23:30 UTC is 7:30 PM in New York (daylight time).
    now = datetime(2039, 6, 1, 0, 0, tzinfo=UTC)
    booking = add_booking(session, add_business(session), datetime(2039, 6, 1, 23, 30, tzinfo=UTC))

    run = run_job(session, adapters, now)

    assert run == ReminderRun(created=1, awaiting_approval=1)
    [reminder] = reminders_for(session, booking)
    assert reminder.status == "pending"
    assert reminder.channel == "email"
    assert reminder.recipient == "ana@example.com"
    assert reminder.recipient_kind == "customer"
    assert reminder.business_id == booking.business_id
    # The pickup time is shown in the business's timezone.
    assert reminder.subject == "Reminder: your ride on Wed 1 Jun 2039, 7:30 PM"
    assert "Hi Ana Ruiz, this is a reminder of your ride on Wed 1 Jun 2039, 7:30 PM" in (
        reminder.body
    )
    assert reminder.sent_at is None
    assert sent_emails(adapters) == []  # nothing goes out until the owner approves


@pytest.mark.parametrize(
    ("hours_ahead", "status"),
    [
        (25, BookingStatus.CONFIRMED),  # beyond the 24 hour window
        (-1, BookingStatus.CONFIRMED),  # already started
        (0, BookingStatus.CONFIRMED),  # starting right now
        (6, BookingStatus.REQUESTED),  # not confirmed: holds no calendar time
        (6, BookingStatus.DECLINED),
        (6, BookingStatus.CANCELLED),
    ],
)
def test_rides_outside_the_window_or_off_the_calendar_get_no_reminder(
    session: Session, adapters: Adapters, hours_ahead: int, status: BookingStatus
) -> None:
    now = fresh_now()
    booking = add_booking(
        session, add_business(session), now + timedelta(hours=hours_ahead), status=status
    )

    run = run_job(session, adapters, now)

    assert run == ReminderRun()
    assert reminders_for(session, booking) == []


def test_the_window_edge_is_inclusive(session: Session, adapters: Adapters) -> None:
    now = fresh_now()
    booking = add_booking(session, add_business(session), now + timedelta(hours=24))

    run_job(session, adapters, now)

    assert len(reminders_for(session, booking)) == 1


def test_the_window_comes_from_the_business_config(session: Session, adapters: Adapters) -> None:
    now = fresh_now()
    business = add_business(session, {"reminders": {"hours_before": 48}})
    booking = add_booking(session, business, now + timedelta(hours=36))

    run_job(session, adapters, now)

    assert len(reminders_for(session, booking)) == 1


def test_with_auto_send_on_the_reminder_goes_out_at_once(
    session: Session, adapters: Adapters
) -> None:
    now = fresh_now()
    business = add_business(session, {"reminders": {"auto_send": True}})
    booking = add_booking(session, business, now + timedelta(hours=20))

    run = run_job(session, adapters, now)

    assert run == ReminderRun(created=1, sent=1)
    [reminder] = reminders_for(session, booking)
    assert reminder.status == "sent"
    assert reminder.sent_at is not None
    assert reminder.provider_message_id is not None
    [email] = sent_emails(adapters)
    assert email.to == "ana@example.com"
    assert email.subject == reminder.subject


@pytest.mark.parametrize("auto_send", [False, True])
def test_running_the_job_twice_reminds_a_ride_once(
    session: Session, adapters: Adapters, auto_send: bool
) -> None:
    now = fresh_now()
    business = add_business(session, {"reminders": {"auto_send": auto_send}})
    booking = add_booking(session, business, now + timedelta(hours=10))

    first = run_job(session, adapters, now)
    second = run_job(session, adapters, now + timedelta(hours=1))

    assert first.created == 1
    assert second == ReminderRun()
    assert len(reminders_for(session, booking)) == 1
    assert len(sent_emails(adapters)) == (1 if auto_send else 0)


def test_concurrent_runs_remind_each_ride_once(engine: Engine, adapters: Adapters) -> None:
    now = fresh_now()
    with Session(engine) as session:
        business = add_business(session, {"reminders": {"auto_send": True}})
        ids = [add_booking(session, business, now + timedelta(hours=h)).id for h in (2, 3, 4)]

    def one_run(_: int) -> ReminderRun:
        with Session(engine) as session:
            return run_job(session, adapters, now)

    with ThreadPoolExecutor(max_workers=6) as pool:
        runs = list(pool.map(one_run, range(6)))

    assert sum(run.created for run in runs) == 3
    assert sum(run.sent for run in runs) == 3
    assert len(sent_emails(adapters)) == 3
    with Session(engine) as session:
        for booking_id in ids:
            assert len(reminders_for(session, session.get_one(Booking, booking_id))) == 1


def test_a_ride_without_a_customer_email_waits_until_it_has_one(
    session: Session, adapters: Adapters
) -> None:
    now = fresh_now()
    booking = add_booking(session, add_business(session), now + timedelta(hours=5), email="")

    assert run_job(session, adapters, now) == ReminderRun(not_sendable=1)
    assert reminders_for(session, booking) == []

    booking.fields = {**booking.fields, "email": "ana@example.com"}
    session.commit()

    assert run_job(session, adapters, now).created == 1


def test_with_email_turned_off_nothing_is_stored(session: Session) -> None:
    now = fresh_now()
    booking = add_booking(session, add_business(session), now + timedelta(hours=5))
    adapters = dataclasses.replace(build_adapters(suite_settings()), email=DisabledEmail())

    assert run_job(session, adapters, now) == ReminderRun(not_sendable=1)
    assert reminders_for(session, booking) == []


class FailingEmail:
    def send(self, message: EmailMessage) -> SendResult:
        raise RuntimeError("provider is down")


def test_a_failed_auto_send_is_stored_and_not_sent_again(session: Session) -> None:
    now = fresh_now()
    business = add_business(session, {"reminders": {"auto_send": True}})
    booking = add_booking(session, business, now + timedelta(hours=5))
    adapters = dataclasses.replace(build_adapters(suite_settings()), email=FailingEmail())

    assert run_job(session, adapters, now) == ReminderRun(created=1, failed=1)
    assert run_job(session, adapters, now) == ReminderRun()
    [reminder] = reminders_for(session, booking)
    assert reminder.status == "failed"
    assert reminder.error == "provider is down"


def test_businesses_without_reminders_or_with_a_broken_config_are_skipped(
    session: Session, adapters: Adapters, tmp_path: Path
) -> None:
    (tmp_path / "car_service.yaml").write_text((VERTICALS / "car_service.yaml").read_text())
    # The factory config has a confirmation template but no reminder one.
    (tmp_path / "no_reminders.yaml").write_text(yaml.safe_dump(minimal_config()))
    now = fresh_now()
    pickup = now + timedelta(hours=5)
    quiet = add_booking(session, add_business(session, vertical="no_reminders"), pickup)
    broken = add_booking(session, add_business(session, vertical="no_such_vertical"), pickup)
    fine = add_booking(session, add_business(session), pickup)

    run = create_due_reminders(session, adapters, tmp_path, now)

    assert run == ReminderRun(created=1, awaiting_approval=1)
    assert reminders_for(session, quiet) == []
    assert reminders_for(session, broken) == []
    assert len(reminders_for(session, fine)) == 1


def test_a_reminder_makes_a_payment_link_only_when_its_template_asks_for_one(
    session: Session,
) -> None:
    # Card payment on, so a message that lists the payment instructions makes a link.
    car_service = load_vertical("car_service", VERTICALS)
    methods = [
        {**m.model_dump(mode="json"), "enabled": m.key == "card"}
        for m in car_service.payment_methods
    ]
    sending = {"payment_methods": methods, "reminders": {"auto_send": True}}
    asks = {
        **sending,
        "templates": {
            "reminder": {"subject": "Ride on {pickup_at}", "body": "{payment_instructions}"}
        },
    }
    now = fresh_now()
    payments = CountingPayments()
    adapters = dataclasses.replace(build_adapters(suite_settings()), payments=payments)
    plain = add_booking(session, add_business(session, sending), now + timedelta(hours=3))
    with_link = add_booking(session, add_business(session, asks), now + timedelta(hours=4))
    for booking in (plain, with_link):
        booking.quote_total = Decimal("120.00")
        booking.quote = {"currency": "USD", "lines": [], "total": "120.00"}
    session.commit()

    run = run_job(session, adapters, now)

    assert run == ReminderRun(created=2, sent=2)
    assert payments.links == 1  # only the template with {payment_instructions}
    [plain_reminder] = reminders_for(session, plain)
    [linked_reminder] = reminders_for(session, with_link)
    assert "pay.example.test" not in plain_reminder.body
    assert "https://pay.example.test/mock-pay-" in linked_reminder.body
    # The link is recorded with the reminder, so a payment can be matched to it.
    links = session.scalars(
        select(OnlinePaymentLink).where(OnlinePaymentLink.booking_id.in_([plain.id, with_link.id]))
    ).all()
    assert [link.booking_id for link in links] == [with_link.id]
