"""Online card payments: a `PaymentProvider` creates a link the customer pays through.

Manual methods (Zelle, Cash App, cash, ...) call nothing; their adapters are in
`ridedesk.adapters.manual`.
"""

import uuid
from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel, Field, HttpUrl
from stripe import StripeClient


class PaymentLink(BaseModel):
    url: HttpUrl
    provider_reference: str
    amount: Decimal
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    reference: str


class PaymentProvider(Protocol):
    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        """A link the customer pays through. Raises ValueError for a non-positive amount.

        The reference (the booking number) and the metadata are kept with the
        payment, so a later webhook can be matched back to its booking.
        """
        ...

    def deactivate_link(self, provider_reference: str) -> None:
        """Turn the link off, so the customer can no longer pay through it."""
        ...


class MockPayments:
    def __init__(self) -> None:
        self.deactivated: list[str] = []

    def deactivate_link(self, provider_reference: str) -> None:
        self.deactivated.append(provider_reference)

    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        if amount <= 0:
            raise ValueError("amount must be positive")
        provider_reference = f"mock-pay-{uuid.uuid4().hex}"
        return PaymentLink(
            url=HttpUrl(f"https://pay.example.test/{provider_reference}"),
            provider_reference=provider_reference,
            amount=amount,
            currency=currency,
            reference=reference,
        )


# Stripe takes these in whole units (zero-decimal) or thousandths (three-decimal),
# not cents (https://docs.stripe.com/currencies). RideDesk prices to the cent,
# so a business in one of them cannot take card payments until that is handled.
NOT_TWO_DECIMAL = frozenset(
    {
        # Zero-decimal
        *("BIF", "CLP", "DJF", "GNF", "JPY", "KMF", "KRW", "MGA"),
        *("PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF"),
        # Three-decimal
        *("BHD", "JOD", "KWD", "OMR", "TND"),
    }
)


def minor_units(amount: Decimal, currency: str) -> int:
    """The amount in cents, as Stripe takes a two-decimal currency.

    Refuses a fraction of a cent, and a currency that is not two-decimal.
    """
    if currency.upper() in NOT_TWO_DECIMAL:
        raise ValueError(f"{currency.upper()} is not a two-decimal currency")
    cents = amount * 100
    if not cents.is_finite() or cents != cents.to_integral_value():
        raise ValueError(f"{amount} is not a whole number of cents")
    return int(cents)


class StripePayments:
    """A Stripe Payment Link per call: one card payment of one amount.

    A Payment Link, not a Checkout Session, because a session's URL expires
    within 24 hours and a confirmation is often read days before the ride. The
    link takes one completed payment, then stops. Its metadata is copied to the
    Checkout Session the customer completes, which is how the webhook finds the
    booking (see `ridedesk.api.v1.webhooks`).
    """

    def __init__(self, client: StripeClient) -> None:
        self._client = client

    def deactivate_link(self, provider_reference: str) -> None:
        # A deactivated link shows the customer a page saying so.
        self._client.v1.payment_links.update(provider_reference, params={"active": False})

    def create_link(
        self,
        amount: Decimal,
        currency: str,
        reference: str,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> PaymentLink:
        if amount <= 0:
            raise ValueError("amount must be positive")
        link = self._client.v1.payment_links.create(
            params={
                "line_items": [
                    {
                        "price_data": {
                            "currency": currency.lower(),
                            "unit_amount": minor_units(amount, currency),
                            "product_data": {"name": f"Booking {reference}"},
                        },
                        "quantity": 1,
                    }
                ],
                # Cards settle when the checkout completes, so one event says "paid".
                "payment_method_types": ["card"],
                "restrictions": {"completed_sessions": {"limit": 1}},
                "metadata": {**(metadata or {}), "reference": reference},
            }
        )
        return PaymentLink(
            url=HttpUrl(link.url),
            provider_reference=link.id,
            amount=amount,
            currency=currency,
            reference=reference,
        )
