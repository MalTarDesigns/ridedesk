"""Webhooks from payment providers.

These routes have no owner session, cookie or Origin check: those guard the
owner's browser, and the caller here is Stripe's server. The provider's
signature over the raw body is the only credential, so nothing is read from
the body until it has been verified.
"""

import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

import stripe
from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from ridedesk.adapters.payments import minor_units
from ridedesk.api.deps import SettingsDep
from ridedesk.config.loader import resolve_config
from ridedesk.models import Booking, Business
from ridedesk.payments import (
    LINK_AMOUNT,
    LINK_BOOKING_ID,
    LINK_BUSINESS_ID,
    LINK_CURRENCY,
    LINK_METHOD,
    PaymentError,
    record_provider_payment,
)
from ridedesk.settings import Settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Sent when a customer completes a payment through a Payment Link.
CHECKOUT_COMPLETED = "checkout.session.completed"


class CheckoutSession(BaseModel):
    """The fields RideDesk reads from a Stripe Checkout Session."""

    id: str
    payment_status: str
    amount_total: int | None = None
    currency: str | None = None
    metadata: dict[str, str] = {}


class EventData(BaseModel):
    object: dict[str, Any]


class StripeEvent(BaseModel):
    id: str
    type: str
    data: EventData


class WebhookResult(BaseModel):
    recorded: bool
    detail: str


def _ignored(event_id: str, reason: str) -> WebhookResult:
    # Ids only: the event holds no customer data RideDesk needs to log.
    logger.warning("stripe event %s not recorded: %s", event_id, reason)
    return WebhookResult(recorded=False, detail=reason)


def _record_checkout(
    engine: Engine, settings: Settings, event_id: str, checkout: CheckoutSession
) -> WebhookResult:
    """Record a paid checkout against the booking its metadata names, if it checks out.

    The metadata was set by RideDesk when it made the link, and the event is
    signed, so it is trusted to name the booking. It is still checked: the
    booking must belong to the business named beside it, and the amount and
    currency paid must be exactly what the link asked for, in the business's
    own currency.
    """
    if checkout.payment_status != "paid":
        return _ignored(event_id, "checkout not paid")
    meta = checkout.metadata
    try:
        business_id = uuid.UUID(meta.get(LINK_BUSINESS_ID, ""))
        booking_id = uuid.UUID(meta.get(LINK_BOOKING_ID, ""))
        expected = Decimal(meta.get(LINK_AMOUNT, ""))
        expected_cents = minor_units(expected, meta.get(LINK_CURRENCY, ""))
    except (ValueError, InvalidOperation):
        return _ignored(event_id, "metadata not from a RideDesk link")
    currency = meta.get(LINK_CURRENCY, "")
    if (checkout.currency or "").upper() != currency or checkout.amount_total != expected_cents:
        return _ignored(event_id, "amount or currency not what the link asked for")

    with Session(engine) as session:
        booking = session.get(Booking, booking_id)
        if booking is None or booking.business_id != business_id:
            return _ignored(event_id, "booking not found for business")
        business = session.get_one(Business, business_id)
        config = resolve_config(session, business, settings.verticals_dir)
        if currency != config.pricing.currency:
            return _ignored(event_id, "currency not the business's")
        try:
            recorded = record_provider_payment(
                session,
                config,
                booking,
                method=meta.get(LINK_METHOD, ""),
                amount=expected,
                idempotency_key=f"stripe:{event_id}",
                note=f"Stripe checkout {checkout.id}",
            )
        except PaymentError as error:
            return _ignored(event_id, str(error))
    if not recorded:
        return WebhookResult(recorded=False, detail="event already recorded")
    return WebhookResult(recorded=True, detail="payment recorded")


@router.post(
    "/stripe",
    response_model=WebhookResult,
    responses={
        status.HTTP_400_BAD_REQUEST: {"description": "Missing or invalid Stripe signature"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "No webhook signing secret set"},
    },
)
async def stripe_webhook(
    request: Request,
    settings: SettingsDep,
    stripe_signature: Annotated[str | None, Header()] = None,
) -> WebhookResult:
    """Receive a Stripe event, verify its signature, and record a completed payment.

    A verified event always gets a 200, recorded or not, because Stripe would
    only retry the same event. A replayed event is recorded once.
    """
    secret = settings.stripe_webhook_secret
    if secret is None or not secret.get_secret_value():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Stripe webhooks are not set up")
    # The raw bytes, exactly as sent: the signature covers them, not parsed JSON.
    payload = await request.body()
    if not stripe_signature:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Missing Stripe signature")
    try:
        stripe.Webhook.construct_event(payload, stripe_signature, secret.get_secret_value())
        event = StripeEvent.model_validate_json(payload)
    except (ValueError, ValidationError, stripe.SignatureVerificationError) as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Stripe event") from error

    if event.type != CHECKOUT_COMPLETED:
        return WebhookResult(recorded=False, detail="event type not handled")
    try:
        checkout = CheckoutSession.model_validate(event.data.object)
    except ValidationError:
        return _ignored(event.id, "checkout session not readable")
    engine: Engine = request.app.state.engine
    return await run_in_threadpool(_record_checkout, engine, settings, event.id, checkout)
