"""The reminder job: which rides it reminds, approval or auto-send, and never twice."""

import dataclasses
import itertools
import logging
import time
import uuid
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
import yaml
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session

from ridedesk import messages, reminders
from ridedesk.adapters.messages import DisabledEmail, EmailMessage, MockEmail, SendResult
from ridedesk.adapters.payments import MockPayments, PaymentLink
from ridedesk.adapters.registry import Adapters, build_adapters
from ridedesk.config.loader import load_vertical, save_overrides
from ridedesk.models import Booking, BookingStatus, Business, Message, OnlinePaymentLink
from ridedesk.reminders import ReminderRun, create_due_reminders
from ridedesk.templates import TemplateError
from tests.factories import minimal_config, suite_settings
from tests.test_messages import CUSTOMER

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


def counts(run: ReminderRun) -> ReminderRun:
    """The run without `retired`, which can include other tests' finished rides."""
    return dataclasses.replace(run, retired=0)


def test_a_ride_inside_the_window_gets_a_reminder_that_waits_for_approval(
    session: Session, adapters: Adapters
) -> None:
    # 1 June 2039, 23:30 UTC is 7:30 PM in New York (daylight time).
    now = datetime(2039, 6, 1, 0, 0, tzinfo=UTC)
    booking = add_booking(session, add_business(session), datetime(2039, 6, 1, 23, 30, tzinfo=UTC))

    run = run_job(session, adapters, now)

    assert counts(run) == ReminderRun(created=1, awaiting_approval=1)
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

    assert counts(run) == ReminderRun()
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

    assert counts(run) == ReminderRun(created=1, sent=1)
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
    assert counts(second) == ReminderRun()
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

    assert counts(run_job(session, adapters, now)) == ReminderRun(not_sendable=1)
    assert reminders_for(session, booking) == []

    booking.fields = {**booking.fields, "email": "ana@example.com"}
    session.commit()

    assert run_job(session, adapters, now).created == 1


def test_with_email_turned_off_nothing_is_stored(session: Session) -> None:
    now = fresh_now()
    booking = add_booking(session, add_business(session), now + timedelta(hours=5))
    adapters = dataclasses.replace(build_adapters(suite_settings()), email=DisabledEmail())

    assert counts(run_job(session, adapters, now)) == ReminderRun(not_sendable=1)
    assert reminders_for(session, booking) == []


class FailingEmail:
    def send(self, message: EmailMessage) -> SendResult:
        raise RuntimeError("provider is down")


def test_a_failed_auto_send_is_stored_and_not_sent_again(session: Session) -> None:
    now = fresh_now()
    business = add_business(session, {"reminders": {"auto_send": True}})
    booking = add_booking(session, business, now + timedelta(hours=5))
    adapters = dataclasses.replace(build_adapters(suite_settings()), email=FailingEmail())

    assert counts(run_job(session, adapters, now)) == ReminderRun(created=1, failed=1)
    assert counts(run_job(session, adapters, now)) == ReminderRun()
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

    assert counts(run) == ReminderRun(created=1, awaiting_approval=1)
    assert reminders_for(session, quiet) == []
    assert reminders_for(session, broken) == []
    assert len(reminders_for(session, fine)) == 1


class LinkPayments(MockPayments):
    """Mock payments that count the links made and can refuse to turn one off."""

    def __init__(self, *, refuse_deactivation: bool = False) -> None:
        super().__init__()
        self.made: list[str] = []
        self.refuse_deactivation = refuse_deactivation

    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        link = super().create_link(amount, currency, reference, metadata=metadata)
        self.made.append(link.provider_reference)
        return link

    def deactivate_link(self, provider_reference: str) -> None:
        if self.refuse_deactivation:
            raise RuntimeError("the provider is down")
        super().deactivate_link(provider_reference)


def card_on(**extra: Any) -> dict[str, Any]:
    """Overrides that turn on card payment, so `{payment_instructions}` makes a link."""
    car_service = load_vertical("car_service", VERTICALS)
    methods = [
        {**m.model_dump(mode="json"), "enabled": m.key == "card"}
        for m in car_service.payment_methods
    ]
    return {"payment_methods": methods, **extra}


LINK_TEMPLATE = {
    "templates": {"reminder": {"subject": "Ride on {pickup_at}", "body": "{payment_instructions}"}}
}


def priced(session: Session, booking: Booking) -> Booking:
    """Give the booking a total, which a payment link needs."""
    booking.quote_total = Decimal("120.00")
    booking.quote = {"currency": "USD", "lines": [], "total": "120.00"}
    session.commit()
    return booking


def links_of(session: Session, booking: Booking) -> list[OnlinePaymentLink]:
    session.expire_all()
    return list(
        session.scalars(select(OnlinePaymentLink).where(OnlinePaymentLink.booking_id == booking.id))
    )


def test_a_reminder_makes_a_payment_link_only_when_its_template_asks_for_one(
    session: Session,
) -> None:
    now = fresh_now()
    payments = LinkPayments()
    adapters = dataclasses.replace(build_adapters(suite_settings()), payments=payments)
    sending = card_on(reminders={"auto_send": True})
    plain = priced(
        session, add_booking(session, add_business(session, sending), now + timedelta(hours=3))
    )
    with_link = priced(
        session,
        add_booking(
            session, add_business(session, {**sending, **LINK_TEMPLATE}), now + timedelta(hours=4)
        ),
    )

    run = run_job(session, adapters, now)

    assert counts(run) == ReminderRun(created=2, sent=2)
    assert len(payments.made) == 1  # only the template with {payment_instructions}
    [plain_reminder] = reminders_for(session, plain)
    [linked_reminder] = reminders_for(session, with_link)
    assert "pay.example.test" not in plain_reminder.body
    assert "https://pay.example.test/mock-pay-" in linked_reminder.body
    # The link is recorded with the reminder, so a payment can be matched to it.
    assert links_of(session, plain) == []
    [link] = links_of(session, with_link)
    assert (link.message_id, link.active) == (linked_reminder.id, True)


def test_concurrent_runs_make_one_payment_link_per_ride(engine: Engine) -> None:
    now = fresh_now()
    payments = LinkPayments()
    adapters = dataclasses.replace(build_adapters(suite_settings()), payments=payments)
    with Session(engine) as session:
        business = add_business(session, card_on(reminders={"auto_send": True}, **LINK_TEMPLATE))
        ids = [
            priced(session, add_booking(session, business, now + timedelta(hours=h))).id
            for h in (2, 3, 4)
        ]

    def one_run(_: int) -> ReminderRun:
        with Session(engine) as session:
            return run_job(session, adapters, now)

    with ThreadPoolExecutor(max_workers=6) as pool:
        runs = list(pool.map(one_run, range(6)))

    assert sum(run.sent for run in runs) == 3
    assert len(sent_emails(adapters)) == 3
    with Session(engine) as session:
        for booking_id in ids:
            booking = session.get_one(Booking, booking_id)
            [reminder] = reminders_for(session, booking)
            # Any link a losing run made is stored and turned off; one stays live.
            live = [link for link in links_of(session, booking) if link.active]
            assert [link.message_id for link in live] == [reminder.id]
            assert all(
                link.provider_reference in payments.deactivated
                for link in links_of(session, booking)
                if not link.active
            )


@pytest.mark.parametrize("refuse", [False, True])
def test_a_run_that_loses_the_race_turns_off_its_link_and_never_fails(
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    refuse: bool,
) -> None:
    now = fresh_now()
    payments = LinkPayments(refuse_deactivation=refuse)
    adapters = dataclasses.replace(build_adapters(suite_settings()), payments=payments)
    business = add_business(session, card_on(**LINK_TEMPLATE))
    booking = priced(session, add_booking(session, business, now + timedelta(hours=5)))
    run_job(session, adapters, now)
    [winner] = reminders_for(session, booking)
    # A second run that read the ride as unreminded just before the first committed.
    monkeypatch.setattr(reminders, "_not_reminded", sa.true)
    monkeypatch.setattr(reminders, "_has_reminder", lambda session, booking_id: False)

    with caplog.at_level(logging.WARNING):
        run = run_job(session, adapters, now)

    assert counts(run) == ReminderRun()
    assert reminders_for(session, booking) == [winner]
    links = links_of(session, booking)
    [loser] = [link for link in links if link.message_id is None]
    # Stored either way, so `deactivate_links` can try again; off unless the provider refused.
    assert loser.active is refuse
    if refuse:
        assert f"payment link {loser.provider_reference}" in caplog.text
        assert "RuntimeError" in caplog.text
        assert "ana@example.com" not in caplog.text
        assert "the provider is down" not in caplog.text


def test_a_ride_cancelled_while_the_job_waits_for_it_gets_no_reminder(engine: Engine) -> None:
    now = fresh_now()
    adapters = build_adapters(suite_settings())
    with Session(engine) as setup:
        booking_id = add_booking(setup, add_business(setup), now + timedelta(hours=5)).id

    with Session(engine) as owner:
        # The owner's cancel holds the ride while the job reaches it.
        held = owner.scalars(
            select(Booking).where(Booking.id == booking_id).with_for_update()
        ).one()
        with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as job_session:
            future = pool.submit(run_job, job_session, adapters, now)
            time.sleep(0.5)
            held.status = BookingStatus.CANCELLED
            owner.commit()
            run = future.result(timeout=30)

    assert counts(run) == ReminderRun()
    with Session(engine) as session:
        assert reminders_for(session, session.get_one(Booking, booking_id)) == []


def test_auto_send_checks_the_reminder_again_before_sending(
    session: Session, adapters: Adapters
) -> None:
    now = fresh_now()
    skipped = add_booking(session, add_business(session), now + timedelta(hours=5))
    cancelled = add_booking(session, add_business(session), now + timedelta(hours=6))
    run_job(session, adapters, now)
    [skipped_reminder] = reminders_for(session, skipped)
    [cancelled_reminder] = reminders_for(session, cancelled)
    # The owner skipped one and cancelled the other's ride after the claim.
    skipped_reminder.status = "skipped"
    cancelled.status = BookingStatus.CANCELLED
    session.commit()
    config = load_vertical("car_service", VERTICALS)

    for reminder in (skipped_reminder, cancelled_reminder):
        reminders.send_claimed(session, adapters, config, reminder.id, now)

    assert sent_emails(adapters) == []
    assert [m.status for m in reminders_for(session, skipped)] == ["skipped"]
    assert [m.status for m in reminders_for(session, cancelled)] == ["pending"]


def test_a_render_failure_stores_nothing_so_a_fixed_template_is_picked_up(
    session: Session, adapters: Adapters, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = fresh_now()
    booking = add_booking(session, add_business(session), now + timedelta(hours=5))
    real = messages.render_message

    def broken(*args: Any, **kwargs: Any) -> tuple[str, str]:
        raise TemplateError("the template is broken")

    monkeypatch.setattr(messages, "render_message", broken)
    assert counts(run_job(session, adapters, now)) == ReminderRun(not_sendable=1)
    assert reminders_for(session, booking) == []

    monkeypatch.setattr(messages, "render_message", real)
    assert counts(run_job(session, adapters, now)) == ReminderRun(created=1, awaiting_approval=1)


def test_the_job_retires_reminders_whose_ride_is_no_longer_coming_up(
    session: Session, adapters: Adapters
) -> None:
    now = fresh_now()
    payments = LinkPayments()
    adapters = dataclasses.replace(adapters, payments=payments)
    business = add_business(session, card_on(**LINK_TEMPLATE))
    cancelled = priced(session, add_booking(session, business, now + timedelta(hours=5)))
    kept = add_booking(session, business, now + timedelta(hours=6))
    run_job(session, adapters, now)
    cancelled.status = BookingStatus.CANCELLED
    session.commit()

    run = run_job(session, adapters, now + timedelta(minutes=15))

    assert run.retired >= 1
    [retired] = reminders_for(session, cancelled)
    assert (retired.status, retired.error) == ("skipped", "the ride is no longer coming up")
    [link] = links_of(session, cancelled)
    assert link.active is False
    assert link.provider_reference in payments.deactivated
    assert [m.status for m in reminders_for(session, kept)] == ["pending"]


def test_a_run_for_one_business_leaves_every_other_business_alone(
    session: Session, adapters: Adapters
) -> None:
    now = fresh_now()
    mine, theirs = add_business(session), add_business(session)
    my_ride = add_booking(session, mine, now + timedelta(hours=6))
    their_due = add_booking(session, theirs, now + timedelta(hours=7))
    their_reminded = add_booking(session, theirs, now + timedelta(hours=5))
    run_job(session, adapters, now)  # their_reminded gets a pending reminder
    their_reminded.status = BookingStatus.CANCELLED  # so a full run would retire it
    session.delete(reminders_for(session, my_ride)[0])
    session.delete(reminders_for(session, their_due)[0])
    session.commit()

    run = create_due_reminders(session, adapters, VERTICALS, now, business_id=mine.id)

    assert run == ReminderRun(created=1, awaiting_approval=1)
    assert [m.status for m in reminders_for(session, my_ride)] == ["pending"]
    assert reminders_for(session, their_due) == []
    assert [m.status for m in reminders_for(session, their_reminded)] == ["pending"]
