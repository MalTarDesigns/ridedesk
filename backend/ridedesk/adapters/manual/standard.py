"""The adapter every manual method uses unless a module registers its own."""

from ridedesk.adapters.manual.base import ManualMethod, PaymentDue
from ridedesk.config.schema import PaymentMethod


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


STANDARD: ManualMethod = StandardManualMethod()
