"""Sample data for the demo business, so every dashboard screen has something to show.

Everything goes through the functions the API uses: requests are assessed,
held and approved or declined like the widget's and the inbox's, drivers are
assigned and payments recorded by the same rules, reminders come from the
reminder job, and AI drafts and the quick-add parse are real model calls,
answered by the mock model when no real one is set up.

The one exception is last week's rides. Every path that saves or approves a
booking refuses a pickup time in the past, so those rows are written directly.
They are still validated, priced and flagged by `assess_request`, run as of
the moment each was booked, and their timestamps are set to match.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from ridedesk.adapters.llm import MockLlm
from ridedesk.adapters.registry import Adapters
from ridedesk.assessment import Assessment, assess_request
from ridedesk.availability import hold_and_commit, hold_window, is_available, lock_business
from ridedesk.config.loader import resolve_config
from ridedesk.config.schema import BusinessConfig
from ridedesk.drivers import set_driver
from ridedesk.inbox import SlotTakenError, approve, decline
from ridedesk.intake import parse_intake
from ridedesk.messages import send_booking_confirmation
from ridedesk.models import (
    Booking,
    BookingSource,
    BookingStatus,
    Business,
    Driver,
    Payment,
    PaymentKind,
)
from ridedesk.payments import booking_total, deposit_due, record_payment
from ridedesk.reminders import create_due_reminders
from ridedesk.reports import current_week, week_bounds
from ridedesk.suggestions import draft_suggestion, is_unusual

DRIVERS = [
    ("Marcus Bell", "+1 555 0141", True),
    ("Priya Natarajan", "+1 555 0142", True),
    ("Diego Ramos", "+1 555 0143", True),
    ("Tom Whitfield", "+1 555 0144", False),
]

# What the mock model answers, in the order the calls are made. A real model
# writes its own; these only stand in when RIDEDESK_LLM_PROVIDER is mock.
GROUP_DRAFT = {
    "reply": "Thank you for thinking of us for your group. Our Executive Sprinter seats "
    "all ten of you. How many bags will you bring, and will you need a ride back later?",
    "flags": [],
}
WEDDING_DRAFT = {
    "reply": "Congratulations on your wedding! We would be glad to drive you. Could you "
    "confirm the address of the photo stop and the time you need to reach the reception?",
    "flags": [
        {"key": "wedding", "reason": "The customer is booking for her wedding day."},
        {"key": "multi_stop", "reason": "A stop for photos on the way to the reception."},
    ],
}
QUICK_ADD_TEXT = (
    "Lucia Moreno, 555 0177, lucia.moreno@example.com. SUV for 4 hours next week, "
    "picking up 4 at 350 5th Ave, New York, for meetings around Midtown."
)


@dataclass(frozen=True)
class PastRide:
    """One of last week's rides: when it was booked, answered and paid, from last Monday."""

    day: int  # 0 is Monday
    pickup: time
    booked: tuple[int, time]  # (day, time) it came in
    fields: dict[str, Any]
    driver: int  # index into DRIVERS
    source: BookingSource = BookingSource.PHONE
    answered_after: timedelta | None = None  # online requests only
    paid_by: str | None = None


def _customer(name: str, phone: str, **trip: Any) -> dict[str, Any]:
    email = name.lower().replace(" ", ".") + "@example.com"
    return {"name": name, "phone": phone, "email": email, **trip}


PAST_RIDES = [
    PastRide(
        day=0,
        pickup=time(7, 30),
        booked=(-3, time(16, 0)),
        fields=_customer(
            "Nora Lindqvist",
            "+1 555 0151",
            trip_type="airport",
            pickup="12 W 81st St, New York",
            dropoff="JFK Airport",
            airport="JFK",
            passengers=2,
            vehicle_class="sedan",
        ),
        driver=0,
        paid_by="zelle",
    ),
    PastRide(
        day=0,
        pickup=time(18, 0),
        booked=(0, time(8, 3)),
        fields=_customer(
            "Tariq Haddad",
            "+1 555 0152",
            trip_type="point_to_point",
            pickup="88 Atlantic Ave, Brooklyn",
            dropoff="1 Main St, White Plains",
            passengers=4,
            vehicle_class="suv",
        ),
        driver=1,
        source=BookingSource.ONLINE,
        answered_after=timedelta(minutes=9),
        paid_by="cash_app",
    ),
    PastRide(
        day=1,
        pickup=time(10, 0),
        booked=(0, time(12, 30)),
        fields=_customer(
            "Elena Petrova",
            "+1 555 0153",
            trip_type="hourly",
            pickup="200 Park Ave, New York",
            passengers=2,
            vehicle_class="sedan",
            hours=3,
        ),
        driver=0,
        paid_by="cash",
    ),
    PastRide(
        day=2,
        pickup=time(13, 0),
        booked=(1, time(9, 15)),
        fields=_customer(
            "Samuel Okafor",
            "+1 555 0154",
            trip_type="corporate",
            pickup="1 World Trade Center, New York",
            dropoff="500 Hudson St, Hoboken",
            passengers=1,
            vehicle_class="sedan",
        ),
        driver=2,
        source=BookingSource.ONLINE,
        answered_after=timedelta(minutes=45),
        paid_by="zelle",
    ),
    PastRide(
        day=3,
        pickup=time(8, 0),
        booked=(2, time(14, 0)),
        fields=_customer(
            "Isabel Cruz",
            "+1 555 0155",
            trip_type="airport",
            pickup="LaGuardia Airport",
            dropoff="45 Grand St, Jersey City",
            airport="LGA",
            passengers=5,
            vehicle_class="suv",
        ),
        driver=1,
        source=BookingSource.ONLINE,
        answered_after=timedelta(hours=3),
        paid_by="cash",
    ),
    PastRide(
        day=3,
        pickup=time(20, 0),
        booked=(1, time(11, 0)),
        fields=_customer(
            "Victor Huang",
            "+1 555 0156",
            trip_type="event",
            pickup="30 Rockefeller Plaza, New York",
            dropoff="Barclays Center, Brooklyn",
            passengers=9,
            vehicle_class="sprinter",
        ),
        driver=2,
        paid_by="zelle",
    ),
    PastRide(
        day=5,
        pickup=time(11, 0),
        booked=(3, time(17, 45)),
        fields=_customer(
            "Amara Nwosu",
            "+1 555 0157",
            trip_type="hourly",
            pickup="15 Central Park W, New York",
            passengers=3,
            vehicle_class="suv",
            hours=4,
        ),
        driver=1,
        paid_by="cash_app",
    ),
    PastRide(
        day=5,
        pickup=time(22, 0),
        booked=(4, time(19, 20)),
        fields=_customer(
            "Felix Wagner",
            "+1 555 0158",
            trip_type="point_to_point",
            pickup="230 Fifth Ave, New York",
            dropoff="70 Pine St, New York",
            passengers=2,
            vehicle_class="sedan",
        ),
        driver=0,
        source=BookingSource.ONLINE,
        answered_after=timedelta(minutes=25),
    ),
]


class IncompleteSampleDataError(RuntimeError):
    """A step failed after the first write, so the business holds part of the sample."""


def add_sample_data(
    session: Session, business: Business, adapters: Adapters, verticals_dir: Path, now: datetime
) -> str:
    """Add the sample data to a business with no bookings and no drivers; otherwise change nothing.

    Raises IncompleteSampleDataError when a step fails after the first write.
    """
    has_any = [
        session.scalars(select(model.id).where(model.business_id == business.id)).first()
        for model in (Booking, Driver)
    ]
    if any(has_any):
        return f"'{business.slug}' already has sample data; nothing added"
    config = resolve_config(session, business, verticals_dir)
    sample = _Sample(session, business, config, adapters, now)
    try:
        drivers = sample.drivers()
        sample.inbox()
        sample.upcoming(drivers)
        sample.last_week(drivers)
        create_due_reminders(session, adapters, verticals_dir, now, business_id=business.id)
        if isinstance(adapters.llm, MockLlm) and adapters.llm.responses:
            raise RuntimeError("answers were queued for the mock model that no call used")
    except Exception as error:
        session.rollback()
        raise IncompleteSampleDataError(
            f"The sample data for '{business.slug}' is incomplete ({type(error).__name__}: "
            f"{error}). Reset the database as docs/testing-guide.md describes under "
            '"Resetting", then seed again.'
        ) from error
    count = len(session.scalars(select(Booking.id).where(Booking.business_id == business.id)).all())
    return f"Added sample data to '{business.slug}': {len(drivers)} drivers, {count} bookings"


class _Sample:
    def __init__(
        self,
        session: Session,
        business: Business,
        config: BusinessConfig,
        adapters: Adapters,
        now: datetime,
    ) -> None:
        self.session, self.business, self.config = session, business, config
        self.adapters, self.now = adapters, now
        self.zone = ZoneInfo(business.timezone)
        self.today = now.astimezone(self.zone).date()
        # Requests never date from before this week, so seeding early on a
        # Monday cannot add them to last week's response times.
        self.week_start, _ = week_bounds(current_week(now, business.timezone), business.timezone)

    def at(self, day: date, clock: time) -> str:
        """A naive local time, as the booking form sends it."""
        return datetime.combine(day, clock).isoformat()

    def in_days(self, days: int, clock: time) -> str:
        return self.at(self.today + timedelta(days=days), clock)

    def assess(self, fields: dict[str, Any], now: datetime | None = None) -> Assessment:
        return assess_request(
            fields, self.config, self.adapters.maps, self.business.timezone, now or self.now
        )

    def booking(
        self, assessed: Assessment, source: BookingSource, created_at: datetime, **values: Any
    ) -> Booking:
        quote = assessed.quote
        booking = Booking(
            business_id=self.business.id,
            source=source,
            fields=assessed.fields,
            quote=quote.model_dump(mode="json") if quote else None,
            quote_total=quote.total if quote else None,
            flags=[flag.model_dump() for flag in assessed.flags],
            created_at=created_at,
            **values,
        )
        self.session.add(booking)
        return booking

    def queue(self, response: dict[str, Any]) -> None:
        if isinstance(self.adapters.llm, MockLlm):
            self.adapters.llm.queue(response)

    def drivers(self) -> list[Driver]:
        drivers = [
            Driver(business_id=self.business.id, name=name, phone=phone, active=active)
            for name, phone, active in DRIVERS
        ]
        self.session.add_all(drivers)
        self.session.commit()
        return drivers

    def request(
        self, fields: dict[str, Any], minutes_ago: int, draft: dict[str, Any] | None = None
    ) -> Booking:
        """An online request, saved like the widget's, with a draft reply when it is unusual."""
        assessed = self.assess(fields)
        booking = self.booking(
            assessed,
            BookingSource.ONLINE,
            max(self.now - timedelta(minutes=minutes_ago), self.week_start),
            status=BookingStatus.REQUESTED,
        )
        hold_window(booking, assessed.window)
        self.session.commit()
        if is_unusual(self.config, booking.fields, booking.flags):
            if draft is not None:
                self.queue(draft)
            engine = cast(Engine, self.session.get_bind())
            draft_suggestion(
                engine, booking.id, self.config, self.adapters.llm, self.business.timezone
            )
            self.session.refresh(booking)
        return booking

    def inbox(self) -> None:
        self.request(
            _customer(
                "Jordan Ellis",
                "+1 555 0161",
                trip_type="airport",
                pickup="410 E 54th St, New York",
                dropoff="JFK Airport",
                airport="JFK",
                passengers=2,
                vehicle_class="sedan",
                pickup_at=self.in_days(2, time(7, 0)),
            ),
            minutes_ago=35,
        )
        self.request(
            _customer(
                "Kwame Mensah",
                "+1 555 0162",
                trip_type="point_to_point",
                pickup="1 Lincoln Center Plaza, New York",
                dropoff="600 Ocean Pkwy, Brooklyn",
                passengers=10,
                vehicle_class="sprinter",
                pickup_at=self.in_days(4, time(23, 30)),
            ),
            minutes_ago=90,
            draft=GROUP_DRAFT,
        )
        self.request(
            _customer(
                "Sofia Marin",
                "+1 555 0163",
                trip_type="event",
                pickup="21 Cedar St, Hastings-on-Hudson",
                dropoff="1 Shore Rd, New Rochelle",
                passengers=5,
                vehicle_class="suv",
                pickup_at=self.in_days(6, time(15, 0)),
                notes="It is our wedding day! We would like a short stop at Untermyer Gardens "
                "for photos on the way. White ribbons on the car if possible.",
            ),
            minutes_ago=150,
            draft=WEDDING_DRAFT,
        )
        declined = self.request(
            _customer(
                "Hannah Lowe",
                "+1 555 0164",
                trip_type="point_to_point",
                pickup="9 Station Plaza, Port Washington",
                dropoff="Penn Station, New York",
                passengers=2,
                vehicle_class="sedan",
                pickup_at=self.in_days(5, time(6, 15)),
            ),
            minutes_ago=300,
        )
        decline(self.session, declined, self.now)
        approved = self.request(
            _customer(
                "Ravi Patel",
                "+1 555 0165",
                trip_type="airport",
                pickup="LaGuardia Airport",
                dropoff="77 W 55th St, New York",
                airport="LGA",
                passengers=1,
                vehicle_class="sedan",
                pickup_at=self.in_days(8, time(11, 0)),
            ),
            minutes_ago=40,
        )
        approve(
            self.session, approved, self.config, self.adapters, self.business.timezone, self.now
        )
        send_booking_confirmation(self.session, self.adapters, self.config, approved)
        self.session.commit()

    def phone(self, fields: dict[str, Any], owner_price: Decimal | None = None) -> Booking:
        """A phone booking, confirmed and holding the calendar like the owner's own save."""
        assessed = self.assess(fields)
        lock_business(self.session, self.business.id)
        if not is_available(self.adapters.calendar, self.business.id, assessed.window):
            raise SlotTakenError
        booking = self.booking(
            assessed,
            BookingSource.PHONE,
            self.now,
            status=BookingStatus.CONFIRMED,
            approved_at=self.now,
            owner_price=owner_price,
        )
        hold_and_commit(self.session, self.adapters.calendar, booking, assessed.window)
        return booking

    def upcoming(self, drivers: list[Driver]) -> None:
        # About 20 hours out: inside the 24-hour no-driver warning and reminder
        # window, past the 12-hour last-minute flag, and never on the hour.
        soon = (self.now + timedelta(hours=20)).replace(minute=15, second=0, microsecond=0)
        local_soon = soon.astimezone(self.zone)
        self.phone(
            _customer(
                "Mei Chen",
                "+1 555 0171",
                trip_type="airport",
                pickup="LaGuardia Airport",
                dropoff="300 E 40th St, New York",
                airport="LGA",
                passengers=2,
                vehicle_class="sedan",
                pickup_at=self.at(local_soon.date(), local_soon.time()),
            )
        )

        deposit_ride = self.phone(
            _customer(
                "Owen Brooks",
                "+1 555 0172",
                trip_type="corporate",
                pickup="25 Broadway, New York",
                dropoff="100 Campus Dr, Florham Park",
                passengers=2,
                vehicle_class="sedan",
                pickup_at=self.in_days(3, time(14, 30)),
            )
        )
        set_driver(self.session, deposit_ride, drivers[0].id)
        # The deposit the payment panel asks for: Zelle's 25% in the default config.
        deposit = deposit_due(self.config, booking_total(deposit_ride))
        if deposit is not None:
            record_payment(
                self.session,
                self.config,
                deposit_ride,
                kind=PaymentKind.PAYMENT,
                method="zelle",
                amount=deposit,
                note="Deposit",
            )

        # The owner pasted the customer's message into quick add, then saved the
        # booking at his own price.
        self.queue(
            {
                "fields": [
                    {"key": "name", "value": "Lucia Moreno", "confidence": 0.98},
                    {"key": "phone", "value": "555 0177", "confidence": 0.9},
                    {"key": "email", "value": "lucia.moreno@example.com", "confidence": 0.98},
                    {"key": "trip_type", "value": "hourly", "confidence": 0.9},
                    {"key": "pickup", "value": "350 5th Ave, New York", "confidence": 0.95},
                    {"key": "vehicle_class", "value": "suv", "confidence": 0.95},
                    {"key": "passengers", "value": "4", "confidence": 0.9},
                    {"key": "hours", "value": "4", "confidence": 0.95},
                ],
                "unclear": ["pickup_at"],
            }
        )
        parse_intake(
            self.session,
            self.business.id,
            self.business.timezone,
            self.config,
            self.adapters.llm,
            QUICK_ADD_TEXT,
            self.now,
        )
        self.session.commit()
        priced_ride = self.phone(
            _customer(
                "Lucia Moreno",
                "+1 555 0177",
                trip_type="hourly",
                pickup="350 5th Ave, New York",
                passengers=4,
                vehicle_class="suv",
                hours=4,
                pickup_at=self.in_days(7, time(9, 0)),
            ),
            owner_price=Decimal("400.00"),
        )
        set_driver(self.session, priced_ride, drivers[1].id)
        record_payment(
            self.session,
            self.config,
            priced_ride,
            kind=PaymentKind.PAYMENT,
            method="cash",
            amount=Decimal("400.00"),
        )

    def last_week(self, drivers: list[Driver]) -> None:
        monday = current_week(self.now, self.business.timezone) - timedelta(days=7)

        def moment(day: int, clock: time) -> datetime:
            return datetime.combine(monday + timedelta(days=day), clock, self.zone)

        for ride in PAST_RIDES:
            booked = moment(*ride.booked)
            pickup_at = self.at(monday + timedelta(days=ride.day), ride.pickup)
            assessed = self.assess({**ride.fields, "pickup_at": pickup_at}, now=booked)
            answered = booked + ride.answered_after if ride.answered_after else booked
            booking = self.booking(
                assessed,
                ride.source,
                booked,
                status=BookingStatus.CONFIRMED,
                approved_at=answered,
                first_response_at=answered if ride.answered_after else None,
                driver_id=drivers[ride.driver].id,
            )
            hold_window(booking, assessed.window)
            self.session.flush()
            if ride.paid_by and booking.quote_total is not None:
                self.session.add(
                    Payment(
                        business_id=self.business.id,
                        booking_id=booking.id,
                        kind=PaymentKind.PAYMENT,
                        method=ride.paid_by,
                        amount=booking.quote_total,
                        currency=self.config.pricing.currency,
                        created_at=assessed.window[1] + timedelta(minutes=30),
                    )
                )
        self.session.commit()
