"""Manual payment methods: the customer pays outside RideDesk and the owner records it.

A manual method calls nothing. Its adapter only words the method's line in the
confirmation (`ManualMethod.instructions`), from the method's config entry and
what the booking owes. The standard adapter does that from the config alone,
so Zelle, Cash App, Venmo, cash and check need no code at all.

Adding a method that needs its own wording takes two things and no change to
core code:

1. A config entry in `payment_methods` with `kind: manual` and a new key.
2. A module in this package that defines `METHODS`, a dict from that key to an
   adapter. Every module here is imported on first use, so dropping the file in
   registers it.

Recording a payment by the method then works like any other manual method.
"""

import importlib
import pkgutil
from functools import cache

from ridedesk.adapters.manual.base import ManualMethod, PaymentDue
from ridedesk.adapters.manual.standard import STANDARD, StandardManualMethod

__all__ = ["ManualMethod", "PaymentDue", "StandardManualMethod", "manual_method", "registered"]


@cache
def registered() -> dict[str, ManualMethod]:
    """Every adapter a module in this package declares, by method key."""
    found: dict[str, ManualMethod] = {}
    for module_info in pkgutil.iter_modules(__path__):
        module = importlib.import_module(f"{__name__}.{module_info.name}")
        for key, method in getattr(module, "METHODS", {}).items():
            if key in found:
                raise RuntimeError(f"two manual payment adapters claim the key {key!r}")
            found[key] = method
    return found


def manual_method(key: str) -> ManualMethod:
    """The adapter registered for a method key, or the standard one."""
    return registered().get(key, STANDARD)
