"""Webhooks from payment providers.

These routes have no owner session, cookie or Origin check: those guard the
owner's browser, and the caller here is Stripe's server. The provider's
signature over the raw body is the only credential, so the header's shape is
checked before the body is read, the body is read up to a hard cap, and
nothing in it is used until the signature is verified. The widget's public
rate limits and body cap cover `/v1/businesses/...` only, not this route.
"""

import logging
import re
from decimal import Decimal
from typing import Annotated, Any

import stripe
from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from ridedesk.adapters.payments import minor_units
from ridedesk.api.deps import SettingsDep
from ridedesk.config.loader import resolve_config
from ridedesk.config.schema import BusinessConfig
from ridedesk.flags import Flag
from ridedesk.models import Booking, Business, OnlinePaymentLink, PaymentKind
from ridedesk.payments import (
    LINK_BOOKING_ID,
    LINK_BUSINESS_ID,
    PaymentError,
    flag_booking,
    record_provider_payment,
)
from ridedesk.settings import Settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Stripe's events are a few kilobytes; this is far above any of them.
MAX_BODY_BYTES = 256 * 1024
# `t=<unix time>` and at least one `v1=<signature>`, in any order, comma separated.
SIGNATURE_HEADER = re.compile(r"^(?=.*(?:^|,)t=\d+(?:,|$))(?=.*(?:^|,)v1=[^,]+).*$")

# Sent when a customer completes a payment through a Payment Link.
CHECKOUT_COMPLETED = "checkout.session.completed"
# Stripe asks integrations to listen to these for refunds: `charge.refunded`
# does not carry the refund itself (https://docs.stripe.com/api/events/types).
REFUND_EVENTS = frozenset({"refund.created", "refund.updated"})
DISPUTE_CREATED = "charge.dispute.created"


class CheckoutSession(BaseModel):
    """The fields RideDesk reads from a Stripe Checkout Session."""

    id: str
    payment_status: str
    amount_total: int | None = None
    currency: str | None = None
    payment_link: str | None = None
    payment_intent: str | None = None
    metadata: dict[str, str] = {}


class Refund(BaseModel):
    id: str
    amount: int
    currency: str
    payment_intent: str | None = None
    status: str | None = None


class Dispute(BaseModel):
    id: str
    amount: int
    currency: str
    payment_intent: str | None = None
    reason: str | None = None


class EventData(BaseModel):
    object: dict[str, Any]


class StripeEvent(BaseModel):
    id: str
    type: str
    livemode: bool = False
    data: EventData


class WebhookResult(BaseModel):
    recorded: bool
    detail: str


def _ignored(event_id: str, reason: str) -> WebhookResult:
    # Ids only: the event holds no customer data RideDesk needs to log.
    logger.warning("stripe event %s not recorded: %s", event_id, reason)
    return WebhookResult(recorded=False, detail=reason)


def _money(cents: int) -> Decimal:
    """Stripe's minor units back to an amount, for a two-decimal currency."""
    return (Decimal(cents) / 100).quantize(Decimal("0.01"))


def _unrecorded(
    session: Session, booking: Booking, event_id: str, what: str, why: str
) -> WebhookResult:
    """Money moved at Stripe that RideDesk cannot record: flag it for the owner, then commit."""
    reason = f"Stripe {what} could not be recorded: {why}. Check it in the Stripe Dashboard."
    flag_booking(booking, Flag(key="payment_unrecorded", reason=reason))
    session.commit()
    return _ignored(event_id, f"flagged for the owner: {why}")


def _config(session: Session, settings: Settings, booking: Booking) -> BusinessConfig:
    business = session.get_one(Business, booking.business_id)
    return resolve_config(session, business, settings.verticals_dir)


def _link_for_payment(session: Session, payment_intent: str | None) -> OnlinePaymentLink | None:
    if not payment_intent:
        return None
    query = select(OnlinePaymentLink).where(OnlinePaymentLink.provider_payment_id == payment_intent)
    return session.scalars(query).first()


def _record_checkout(
    engine: Engine, settings: Settings, event_id: str, checkout: CheckoutSession
) -> WebhookResult:
    """Record a paid checkout against the booking of the link it was paid through.

    The link must be one RideDesk made and stored, and the metadata the event
    carries must name the same business and booking. The amount and currency
    paid must be exactly the link's, in the business's currency. A paid
    checkout that passes those identity checks but still cannot be recorded
    (wrong amount, a cancelled booking, a currency the business no longer
    uses) is flagged on the booking for the owner.
    """
    if checkout.payment_status != "paid":
        return _ignored(event_id, "checkout not paid")
    meta = checkout.metadata
    with Session(engine) as session:
        link = session.scalars(
            select(OnlinePaymentLink).where(
                OnlinePaymentLink.provider_reference == (checkout.payment_link or "")
            )
        ).one_or_none()
        if link is None:
            return _ignored(event_id, "link not made by RideDesk")
        if (meta.get(LINK_BUSINESS_ID), meta.get(LINK_BOOKING_ID)) != (
            str(link.business_id),
            str(link.booking_id),
        ):
            return _ignored(event_id, "link and metadata disagree")
        booking = session.get_one(Booking, link.booking_id)
        link.provider_payment_id = checkout.payment_intent
        session.commit()

        what = f"payment of {link.currency} {link.amount} (checkout {checkout.id})"
        paid = (checkout.currency or "").upper(), checkout.amount_total
        if paid != (link.currency, minor_units(link.amount, link.currency)):
            got = f"{paid[0]} {_money(paid[1] or 0)}"
            return _unrecorded(session, booking, event_id, what, f"{got} was paid instead")
        config = _config(session, settings, booking)
        if link.currency != config.pricing.currency:
            why = f"the business now charges in {config.pricing.currency}"
            return _unrecorded(session, booking, event_id, what, why)
        try:
            inserted = record_provider_payment(
                session,
                config,
                booking,
                method=link.method,
                amount=link.amount,
                idempotency_key=f"stripe:checkout:{checkout.id}",
                note=f"Stripe checkout {checkout.id} (event {event_id})",
            )
        except PaymentError as error:
            return _unrecorded(session, booking, event_id, what, str(error))
    if not inserted:
        return WebhookResult(recorded=False, detail="already recorded")
    return WebhookResult(recorded=True, detail="payment recorded")


def _record_refund(
    engine: Engine, settings: Settings, event_id: str, refund: Refund
) -> WebhookResult:
    """Record a succeeded refund of a payment taken through a RideDesk link, once per refund."""
    if refund.status != "succeeded":
        return _ignored(event_id, f"refund {refund.status or 'not finished'}")
    with Session(engine) as session:
        link = _link_for_payment(session, refund.payment_intent)
        if link is None:
            return _ignored(event_id, "payment not taken by RideDesk")
        booking = session.get_one(Booking, link.booking_id)
        currency = refund.currency.upper()
        amount = _money(refund.amount)
        what = f"refund of {currency} {amount} ({refund.id})"
        config = _config(session, settings, booking)
        if currency != config.pricing.currency:
            why = f"the business charges in {config.pricing.currency}"
            return _unrecorded(session, booking, event_id, what, why)
        try:
            inserted = record_provider_payment(
                session,
                config,
                booking,
                kind=PaymentKind.REFUND,
                method=link.method,
                amount=amount,
                idempotency_key=f"stripe:refund:{refund.id}",
                note=f"Stripe refund {refund.id} (event {event_id})",
            )
        except PaymentError as error:
            return _unrecorded(session, booking, event_id, what, str(error))
    if not inserted:
        return WebhookResult(recorded=False, detail="already recorded")
    return WebhookResult(recorded=True, detail="refund recorded")


def _flag_dispute(engine: Engine, event_id: str, dispute: Dispute) -> WebhookResult:
    """Flag a disputed payment for the owner. Nothing is recorded: the money is held, not gone."""
    with Session(engine) as session:
        link = _link_for_payment(session, dispute.payment_intent)
        if link is None:
            return _ignored(event_id, "payment not taken by RideDesk")
        booking = session.get_one(Booking, link.booking_id)
        currency = dispute.currency.upper()
        reason = (
            f"The customer disputed the card payment ({dispute.id}, "
            f"{currency} {_money(dispute.amount)}, reason: {dispute.reason or 'none'}). "
            "Respond in the Stripe Dashboard."
        )
        flag_booking(booking, Flag(key="payment_disputed", reason=reason))
        session.commit()
    logger.warning("stripe event %s: dispute %s flagged", event_id, dispute.id)
    return WebhookResult(recorded=False, detail="dispute flagged")


async def _capped_body(request: Request) -> bytes:
    """The raw body, refused with a 413 once it passes MAX_BODY_BYTES."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Body too large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Body too large")
    return bytes(body)


@router.post(
    "/stripe",
    response_model=WebhookResult,
    responses={
        status.HTTP_400_BAD_REQUEST: {"description": "Missing or invalid Stripe signature"},
        status.HTTP_413_CONTENT_TOO_LARGE: {"description": "Body over 256 KiB"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "No webhook signing secret set"},
    },
)
async def stripe_webhook(
    request: Request,
    settings: SettingsDep,
    stripe_signature: Annotated[str | None, Header()] = None,
) -> WebhookResult:
    """Receive a Stripe event, verify its signature, and record what it reports.

    Handles completed checkouts (a payment), succeeded refunds (a refund row)
    and new disputes (a flag on the booking). A verified event always gets a
    200, recorded or not, because Stripe would only retry the same event. Each
    payment and refund is recorded once, however often it is delivered.
    """
    secret = settings.stripe_webhook_secret
    if secret is None or not secret.get_secret_value():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Stripe webhooks are not set up")
    if not stripe_signature or not SIGNATURE_HEADER.match(stripe_signature):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Missing or malformed Stripe-Signature header"
        )
    # The raw bytes, exactly as sent: the signature covers them, not parsed JSON.
    payload = await _capped_body(request)
    try:
        stripe.Webhook.construct_event(payload, stripe_signature, secret.get_secret_value())
        event = StripeEvent.model_validate_json(payload)
    except (ValueError, ValidationError, stripe.SignatureVerificationError) as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Stripe event") from error

    if event.livemode and settings.env != "production":
        return _ignored(event.id, "live-mode event outside production")
    engine: Engine = request.app.state.engine
    try:
        if event.type == CHECKOUT_COMPLETED:
            checkout = CheckoutSession.model_validate(event.data.object)
            return await run_in_threadpool(_record_checkout, engine, settings, event.id, checkout)
        if event.type in REFUND_EVENTS:
            refund = Refund.model_validate(event.data.object)
            return await run_in_threadpool(_record_refund, engine, settings, event.id, refund)
        if event.type == DISPUTE_CREATED:
            dispute = Dispute.model_validate(event.data.object)
            return await run_in_threadpool(_flag_dispute, engine, event.id, dispute)
    except ValidationError:
        return _ignored(event.id, f"{event.type} not readable")
    return WebhookResult(recorded=False, detail="event type not handled")
