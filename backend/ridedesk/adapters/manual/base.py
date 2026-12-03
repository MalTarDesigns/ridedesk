"""What a manual payment method adapter is, and what it is given."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from ridedesk.config.schema import PaymentMethod

CENT = Decimal("0.01")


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
