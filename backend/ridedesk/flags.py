"""Rule-based flags that tell the owner a booking needs a closer look.

Plain code with thresholds from config. The AI may suggest other flags later
(S-8), but these are always computed the same way.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from ridedesk.config.schema import BusinessConfig
from ridedesk.pricing import in_window

FlagKey = Literal["large_group", "last_minute", "long_distance", "after_hours", "missing_info"]


class Flag(BaseModel):
    key: FlagKey
    reason: str


@dataclass(frozen=True)
class FlagFacts:
    """What the rules look at. `pickup_at` is in the business's timezone."""

    pickup_at: datetime
    passengers: int | None
    miles: Decimal | None
    # Pricing inputs the request left out, from PricingError.missing.
    missing: list[str]


def evaluate_flags(facts: FlagFacts, config: BusinessConfig, now: datetime) -> list[Flag]:
    thresholds = config.flags
    flags: list[Flag] = []

    if facts.passengers is not None and facts.passengers >= thresholds.large_group_passengers:
        flags.append(
            Flag(
                key="large_group",
                reason=f"{facts.passengers} passengers "
                f"(flagged at {thresholds.large_group_passengers} or more)",
            )
        )

    lead = facts.pickup_at - now
    if lead < timedelta(hours=thresholds.last_minute_hours):
        hours = int(lead.total_seconds() // 3600)
        flags.append(
            Flag(
                key="last_minute",
                reason=f"pickup in {hours} hours "
                f"(flagged under {thresholds.last_minute_hours} hours)",
            )
        )

    if facts.miles is not None and facts.miles >= thresholds.long_distance_miles:
        flags.append(
            Flag(
                key="long_distance",
                reason=f"{facts.miles} miles (flagged at {thresholds.long_distance_miles} or more)",
            )
        )

    window = config.pricing.after_hours
    if window and in_window(facts.pickup_at.time(), window.start, window.end):
        flags.append(
            Flag(
                key="after_hours",
                reason=f"pickup at {facts.pickup_at:%H:%M}, "
                f"after hours run {window.start:%H:%M} to {window.end:%H:%M}",
            )
        )

    if facts.missing:
        flags.append(
            Flag(key="missing_info", reason="cannot quote without: " + ", ".join(facts.missing))
        )

    return flags
