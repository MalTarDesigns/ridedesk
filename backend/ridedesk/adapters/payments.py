"""Payment adapters.

Online card payments go through a `PaymentProvider` that creates a link.
Manual methods (Zelle, Cash App, cash, ...) call nothing: a `ManualMethod`
words the method's line in the confirmation, from the business config.
"""

import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from pydantic import BaseModel, Field, HttpUrl

from ridedesk.config.schema import PaymentMethod

CENT = Decimal("0.01")


class PaymentLink(BaseModel):
    url: HttpUrl
    provider_reference: str
    amount: Decimal
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    reference: str


class PaymentProvider(Protocol):
    def create_link(self, amount: Decimal, currency: str, reference: str) -> PaymentLink:
        """A link the customer pays through. Raises ValueError for a non-positive amount.

        The reference (the booking number) is kept with the payment, so a later
        webhook can be matched back to its booking.
        """
        ...


class MockPayments:
    def create_link(self, amount: Decimal, currency: str, reference: str) -> PaymentLink:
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


# Manual methods: the customer pays outside RideDesk and the owner records it.
# Nothing is called, so a manual method only words its line in the confirmation.


@dataclass(frozen=True)
class PaymentDue:
    """What a booking owes, for a manual method to word its instructions."""

    reference: str  # the booking number, for the memo
    currency: str
    total: Decimal | None  # None while the booking has no price

    def deposit(self, percent: Decimal) -> Decimal | None:
        """The deposit at `percent` of the total, to the cent, or None if there is none."""
        if self.total is None or percent <= 0:
            return None
        return (self.total * percent / 100).quantize(CENT, rounding=ROUND_HALF_UP)


class ManualMethod(Protocol):
    def instructions(self, method: PaymentMethod, due: PaymentDue) -> str:
        """One line telling the customer how to pay by this method."""
        ...


class StandardManualMethod:
    """Words a method from its config alone: Zelle, Cash App, Venmo, cash and check."""

    def instructions(self, method: PaymentMethod, due: PaymentDue) -> str:
        parts = [f"{method.display_name}: {method.instructions.strip()}"]
        if method.handle:
            parts.append(f"Send to {method.handle}.")
        if method.qr_image_url:
            parts.append(f"Scan to pay: {method.qr_image_url}")
        deposit = due.deposit(method.deposit_percent)
        if deposit is not None:
            percent = f"{method.deposit_percent.normalize():f}"
            parts.append(f"Deposit to hold the ride: {due.currency} {deposit} ({percent}%).")
        return " ".join(parts)


STANDARD_MANUAL_METHOD: ManualMethod = StandardManualMethod()

# A method whose instructions need more than its config registers an adapter
# here under its config key. Every other manual method uses the standard one,
# so a new method is a config entry, plus an entry here if it needs one.
MANUAL_METHODS: dict[str, ManualMethod] = {}


def manual_method(key: str) -> ManualMethod:
    return MANUAL_METHODS.get(key, STANDARD_MANUAL_METHOD)
