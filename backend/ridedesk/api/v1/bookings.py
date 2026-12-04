import logging
import math
import secrets
import traceback
import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Self

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from ridedesk.adapters.registry import Adapters
from ridedesk.api.customers import is_owner_request, limit_address, limits, too_many
from ridedesk.api.deps import (
    AdaptersDep,
    BusinessDep,
    ConfigDep,
    SessionDep,
    unprocessable,
)
from ridedesk.api.v1.public_config import option_labels
from ridedesk.assessment import assess_request, trip_window
from ridedesk.auth import (
    MaybeOwnerDep,
    OwnedBusinessIdDep,
    check_same_origin,
    ensure_owns_business,
)
from ridedesk.availability import hold_and_commit, hold_window, is_available, lock_business
from ridedesk.booking_form import FormError
from ridedesk.config.schema import BusinessConfig, FormField
from ridedesk.drivers import LIVE, needs_driver
from ridedesk.flags import Flag
from ridedesk.messages import MessageError, send_booking_confirmation
from ridedesk.models import (
    HOLDS_CALENDAR,
    Booking,
    BookingSource,
    BookingStatus,
    Driver,
    MessageStatus,
)
from ridedesk.payments import booking_number
from ridedesk.pricing import Quote
from ridedesk.quoting import (
    TripDetails,
    local_time,
    quote_trip,
)
from ridedesk.suggestions import AiSuggestion, draft_suggestion, is_unusual

router = APIRouter(tags=["bookings"])
logger = logging.getLogger(__name__)

JsonScalar = str | int | float | bool | None


class BookingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Phone bookings are the owner's, so `phone` needs him logged in.
    source: BookingSource = BookingSource.ONLINE
    # Keyed by the business's configured form fields.
    fields: dict[str, JsonScalar]
    # Phone bookings only. The owner's own price wins over the calculated quote.
    price: Decimal | None = Field(default=None, gt=0, lt=1_000_000, decimal_places=2)
    # Phone bookings only. Whether to email the customer a confirmation once saved.
    send_confirmation: bool = False
    # A honeypot: the widget hides this field from people, so only a bot fills
    # it in. A filled one gets a made-up receipt and nothing is stored.
    website: str | None = Field(default=None, max_length=500)


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_id: uuid.UUID
    source: BookingSource
    status: BookingStatus
    pickup_at: datetime
    fields: dict[str, Any]
    quote: Quote | None
    # The business's currency, for the owner's price when there is no quote.
    currency: str
    owner_price: Decimal | None
    send_confirmation: bool
    flags: list[Flag]
    driver_id: uuid.UUID | None
    created_at: datetime
    first_response_at: datetime | None
    approved_at: datetime | None
    # Computed when read: a live ride with no driver, inside the warning window.
    needs_driver: bool = False

    @classmethod
    def of(cls, booking: Booking, currency: str) -> Self:
        """The response for a booking. The currency is the business's, from its config."""
        values = {
            name: getattr(booking, name) for name in cls.model_fields if hasattr(booking, name)
        }
        return cls.model_validate({**values, "currency": currency})


def booking_out(
    booking: Booking,
    config: BusinessConfig,
    now: datetime,
    inactive_drivers: Collection[uuid.UUID] = (),
) -> BookingOut:
    """The API shape of a booking, with the no-driver warning worked out for `now`."""
    active = booking.driver_id not in inactive_drivers
    warn = needs_driver(booking, config.drivers.warning_hours, now, driver_active=active)
    return BookingOut.of(booking, config.pricing.currency).model_copy(update={"needs_driver": warn})


def inactive_drivers(business_id: uuid.UUID) -> Select[uuid.UUID]:
    """The ids of the business's deactivated drivers, whose rides need someone else."""
    return select(Driver.id).where(Driver.business_id == business_id, Driver.active.is_(False))


def inactive_driver_ids(session: Session, business_id: uuid.UUID) -> set[uuid.UUID]:
    return set(session.scalars(inactive_drivers(business_id)).all())


class ConfirmationResult(BaseModel):
    """What happened to the confirmation the owner asked for on a phone booking."""

    sent: bool
    # Why it did not go out (no customer email, email turned off, a provider error).
    problem: str | None


class BookingCreated(BookingOut):
    # Only when the owner asked for a confirmation. The booking is saved either way.
    confirmation: ConfirmationResult | None = None


class Estimate(BaseModel):
    currency: str
    total: Decimal


class BookingReceipt(BaseModel):
    """What a customer gets back for an online request, for the website widget.

    Only the reference to quote, the status and the estimated total. Flags and
    their reasons, the price breakdown and the stored fields are the owner's.
    """

    booking_number: str
    status: BookingStatus
    # None when the request could not be priced; the owner follows up.
    estimate: Estimate | None


@router.post(
    "/businesses/{business_id}/bookings",
    status_code=status.HTTP_201_CREATED,
    response_model=BookingCreated | BookingReceipt,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "A phone booking without the owner's login"},
        status.HTTP_403_FORBIDDEN: {"description": "A phone booking sent from another site"},
        status.HTTP_404_NOT_FOUND: {"description": "No business with that id"},
        status.HTTP_409_CONFLICT: {"description": "The business is not free at that time"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "A field does not fit the business's form; each problem names it"
        },
    },
)
def create_booking(
    body: BookingCreate,
    business: BusinessDep,
    config: ConfigDep,
    adapters: AdaptersDep,
    session: SessionDep,
    owner: MaybeOwnerDep,
    request: Request,
    tasks: BackgroundTasks,
) -> BookingCreated | BookingReceipt:
    """Save a booking: an online request for the owner to review, or his phone booking.

    The business's owner gets the whole booking back. Anyone else (a customer
    through the widget) gets a `BookingReceipt`: a booking number, the status and
    the estimated total, nothing internal.

    A request that cannot be priced is still saved, without a quote and with a
    `missing_info` flag, so the owner can follow up instead of losing it.
    Online requests are public and saved as `requested`. A phone booking needs
    the owner logged in and is saved as `confirmed`: he is the one approving.
    Only he can set `price` and `send_confirmation`. A confirmation that cannot
    go out does not undo the booking; `confirmation` says why it was not sent.
    An unusual online request gets an AI draft reply for the owner after the
    response is sent, so the customer never waits on the model.
    """
    phone = body.source == BookingSource.PHONE
    if phone:
        if owner is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
        ensure_owns_business(owner, business.id)
        # Only owner writes are checked: online requests come from the widget on
        # the business's own website, another origin by design.
        check_same_origin(request)
    else:
        owner_only = [key for key in ("price", "send_confirmation") if getattr(body, key)]
        if owner_only:
            raise unprocessable([(("body", key), "only for phone bookings") for key in owner_only])
    now = datetime.now(UTC)
    owner_request = is_owner_request(owner, business.id, request)
    if not owner_request:
        limit_address(limits(request).bookings, request, now)
        if body.website:
            return BookingReceipt(
                booking_number=secrets.token_hex(4).upper(),
                status=BookingStatus.REQUESTED,
                estimate=None,
            )
        if not phone:
            limit_daily_requests(session, business.id, config.widget.daily_booking_limit, now)
    try:
        assessed = assess_request(body.fields, config, adapters.maps, business.timezone, now)
    except FormError as error:
        raise unprocessable(
            [(("body", "fields", key), message) for key, message in error.problems]
        ) from error

    booking_status = BookingStatus.CONFIRMED if phone else BookingStatus.REQUESTED
    # A booking that holds the calendar locks its business from the calendar
    # check to the commit, so two saves for one slot cannot both see it free.
    # A request waiting for the owner holds nothing, so it needs no lock and
    # online requests never queue. Trade-off: a row lock on the business rather
    # than an advisory lock, because it needs no key scheme and ends with the
    # transaction; holding saves for one business queue, nothing at this load.
    if booking_status in HOLDS_CALENDAR:
        lock_business(session, business.id)
    if not is_available(adapters.calendar, business.id, assessed.window):
        raise HTTPException(status.HTTP_409_CONFLICT, "That time is not available")

    booking = Booking(
        business_id=business.id,
        source=body.source,
        status=booking_status,
        approved_at=now if phone else None,
        fields=assessed.fields,
        quote=assessed.quote.model_dump(mode="json") if assessed.quote else None,
        quote_total=assessed.quote.total if assessed.quote else None,
        owner_price=body.price,
        send_confirmation=body.send_confirmation,
        flags=[flag.model_dump() for flag in assessed.flags],
    )
    session.add(booking)
    if booking_status in HOLDS_CALENDAR:
        hold_and_commit(session, adapters.calendar, booking, assessed.window)
    else:
        # A request holds nothing yet; its window is stored for the inbox and
        # re-checked when the owner approves it.
        hold_window(booking, assessed.window)
        session.commit()
    if body.price is not None:
        _log_owner_price(booking)
    unusual = not phone and is_unusual(config, booking.fields, booking.flags)
    if unusual and limits(request).drafts.take(f"business:{business.id}", now) is not None:
        # Over the hourly cap on AI drafts: the owner sees the request without one.
        booking.ai_suggestion = AiSuggestion(status="unavailable").model_dump()
        session.commit()
        unusual = False
    # Built now, while the session is open. Customers get a receipt only.
    response: BookingCreated | BookingReceipt
    if not owner_request:
        response = receipt(booking, config)
    else:
        response = BookingCreated.of(booking, config.pricing.currency).model_copy(
            update={"needs_driver": needs_driver(booking, config.drivers.warning_hours, now)}
        )
        if body.send_confirmation:
            response.confirmation = send_confirmation_email(session, adapters, config, booking)
    if unusual:
        tasks.add_task(
            draft_suggestion,
            request.app.state.engine,
            booking.id,
            config,
            adapters.llm,
            business.timezone,
        )
        # The request's session lives until the response is sent, which is
        # after background tasks run; close it now so its connection is not
        # held while the model answers. Everything returned is already copied.
        session.close()
    return response


def limit_daily_requests(
    session: Session, business_id: uuid.UUID, limit: int, now: datetime
) -> None:
    """429 once the business has taken `limit` online requests in 24 hours.

    Counted in the database, so it holds across restarts and instances.
    """
    since = now - timedelta(days=1)
    count, oldest = session.execute(
        select(func.count(), func.min(Booking.created_at)).where(
            Booking.business_id == business_id,
            Booking.source == BookingSource.ONLINE,
            Booking.created_at > since,
        )
    ).one()
    if count >= limit and oldest is not None:
        wait = max(1, math.ceil((oldest - since).total_seconds()))
        raise too_many(
            wait,
            "This business is not taking more online requests today. Please call them instead.",
        )


def receipt(booking: Booking, config: BusinessConfig) -> BookingReceipt:
    total = booking.quote_total
    return BookingReceipt(
        booking_number=booking_number(booking),
        status=booking.status,
        estimate=Estimate(currency=config.pricing.currency, total=total)
        if total is not None
        else None,
    )


# Fixed lines for the dashboard. The provider's own error stays in the
# message row and the logs, where it cannot leak provider internals to a screen.
EMAIL_FAILED = "the email service did not accept it"
SEND_FAILED = "something went wrong while sending it"


def send_confirmation_email(
    session: Session, adapters: Adapters, config: BusinessConfig, booking: Booking
) -> ConfirmationResult:
    """Email the customer, after the booking is committed, so a failure never loses it."""
    booking_id, business_id = str(booking.id), str(booking.business_id)
    try:
        message = send_booking_confirmation(session, adapters, config, booking)
    except MessageError as error:
        # Our own wording (no email on the booking, email turned off), safe to show.
        return ConfirmationResult(sent=False, problem=str(error))
    except Exception as error:
        session.rollback()
        # The exception text may hold customer details, so log its type and the
        # frames only, never the message.
        logger.error(
            "confirmation send failed on booking %s: %s",
            booking_id,
            type(error).__name__,
            extra={
                "booking_id": booking_id,
                "business_id": business_id,
                "error_type": type(error).__name__,
                "trace": "".join(traceback.format_tb(error.__traceback__)),
            },
        )
        return ConfirmationResult(sent=False, problem=SEND_FAILED)
    if message.status != MessageStatus.SENT:
        return ConfirmationResult(sent=False, problem=EMAIL_FAILED)
    return ConfirmationResult(sent=True, problem=None)


def _log_owner_price(booking: Booking) -> None:
    quoted = booking.quote_total
    price = booking.owner_price
    difference = price - quoted if price is not None and quoted is not None else None
    logger.info(
        "owner price %s on booking %s (quoted %s, difference %s)",
        booking.owner_price,
        booking.id,
        quoted,
        difference,
        extra={
            "booking_id": str(booking.id),
            "business_id": str(booking.business_id),
            "quoted": str(quoted) if quoted is not None else None,
            "owner_price": str(booking.owner_price),
            "difference": str(difference) if difference is not None else None,
        },
    )


class BookingForm(BaseModel):
    currency: str
    fields: list[FormField]
    # For selects whose options are keys of another config section (vehicle
    # classes, trip types): field key, then option key, then its label.
    option_labels: dict[str, dict[str, str]]


@router.get(
    "/businesses/{business_id}/booking-form",
    response_model=BookingForm,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
        status.HTTP_404_NOT_FOUND: {"description": "Not the logged-in owner's business"},
    },
)
def get_booking_form(_: OwnedBusinessIdDep, config: ConfigDep) -> BookingForm:
    """The business's booking form fields, in order, so the dashboard draws them from config."""
    return BookingForm(
        currency=config.pricing.currency,
        fields=config.form_fields,
        option_labels=option_labels(config),
    )


class BookingPreview(BaseModel):
    # None when the trip cannot be priced yet; `missing` and `problem` say why.
    quote: Quote | None
    missing: list[str]
    problem: str | None
    available: bool


@router.post(
    "/businesses/{business_id}/bookings/preview",
    response_model=BookingPreview,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
        status.HTTP_404_NOT_FOUND: {"description": "Not the logged-in owner's business"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "A detail does not parse"},
    },
)
def preview_booking(
    details: TripDetails,
    _: OwnedBusinessIdDep,
    business: BusinessDep,
    config: ConfigDep,
    adapters: AdaptersDep,
) -> BookingPreview:
    """The quote and the calendar answer a booking with these details would get. Saves nothing."""
    try:
        pickup_at = local_time(details.pickup_at, business.timezone)
    except FormError as error:
        raise unprocessable(
            [(("body", key), message) for key, message in error.problems]
        ) from error
    priced = quote_trip(details, config, adapters.maps, business.timezone)
    window = trip_window(pickup_at, priced, details, config)
    return BookingPreview(
        quote=priced.quote,
        missing=priced.missing,
        problem=priced.problem,
        available=is_available(adapters.calendar, business.id, window),
    )


@router.get(
    "/businesses/{business_id}/bookings",
    response_model=list[BookingOut],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
        status.HTTP_404_NOT_FOUND: {"description": "Not the logged-in owner's business"},
    },
)
def list_bookings(
    business_id: OwnedBusinessIdDep,
    config: ConfigDep,
    session: SessionDep,
    # Instants need a timezone; a naive time would be read differently by each server.
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    unassigned: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[BookingOut]:
    """The owner's bookings by pickup time, optionally within [start, end) or
    only those with no driver yet."""
    query = select(Booking).where(Booking.business_id == business_id)
    if start is not None:
        query = query.where(Booking.pickup_at >= start)
    if end is not None:
        query = query.where(Booking.pickup_at < end)
    if unassigned:
        # Live rides with no driver, or with one who has been deactivated.
        query = query.where(
            Booking.status.in_(LIVE),
            or_(
                Booking.driver_id.is_(None),
                Booking.driver_id.in_(inactive_drivers(business_id)),
            ),
        )
    rows = session.scalars(query.order_by(Booking.pickup_at, Booking.id).limit(limit))
    inactive = inactive_driver_ids(session, business_id)
    now = datetime.now(UTC)
    return [booking_out(row, config, now, inactive) for row in rows]


@router.get(
    "/businesses/{business_id}/bookings/{booking_id}",
    response_model=BookingOut,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
        status.HTTP_404_NOT_FOUND: {"description": "No such booking for this owner"},
    },
)
def get_booking(
    business_id: OwnedBusinessIdDep,
    booking_id: uuid.UUID,
    config: ConfigDep,
    session: SessionDep,
) -> BookingOut:
    booking = owned_booking(session, business_id, booking_id)
    inactive = inactive_driver_ids(session, business_id)
    return booking_out(booking, config, datetime.now(UTC), inactive)


def owned_booking(session: Session, business_id: uuid.UUID, booking_id: uuid.UUID) -> Booking:
    booking = session.get(Booking, booking_id)
    # Scoped by business too, so a booking id from another tenant is simply not found.
    if booking is None or booking.business_id != business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such booking")
    return booking
