"""Sliding-window rate limits for the public widget routes.

The counts live in this process's memory, like `LoginThrottle`: each server
process counts on its own and a restart forgets them. v1 runs one instance, so
that is the limit. With several instances (S-18) the edge does the real rate
limiting (a Cloudflare rule) and these stay as a per-instance backstop.
"""

import math
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

# Past this many tracked keys, sweep out the ones with no recent hits, so a
# flood of addresses cannot grow memory without bound.
_SWEEP_AT = 10_000


class SlidingWindow:
    """At most `limit` hits per key within `window`."""

    def __init__(self, limit: int, window: timedelta) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[datetime]] = {}
        # Sync endpoints run in FastAPI's thread pool, so calls can overlap.
        self._lock = threading.Lock()

    def take(self, key: str, now: datetime) -> int | None:
        """Count a hit and return None, or return the seconds to wait (not counted)."""
        with self._lock:
            if len(self._hits) > _SWEEP_AT:
                for stale in list(self._hits):
                    self._recent(stale, now)
            hits = self._recent(key, now)
            if len(hits) >= self.limit:
                return max(1, math.ceil((hits[0] + self.window - now).total_seconds()))
            self._hits.setdefault(key, hits).append(now)
            return None

    def _recent(self, key: str, now: datetime) -> deque[datetime]:
        hits = self._hits.get(key, deque())
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if not hits:
            self._hits.pop(key, None)
        return hits


@dataclass
class PublicLimits:
    """The limits on what anyone on the internet can ask for."""

    # Per address: the widget asks for a quote as the customer types (debounced).
    quotes: SlidingWindow = field(default_factory=lambda: SlidingWindow(30, timedelta(minutes=1)))
    # Per address: a real customer sends one request, maybe a few.
    bookings: SlidingWindow = field(default_factory=lambda: SlidingWindow(5, timedelta(minutes=10)))
    # Per address: browsers cache a preflight (Access-Control-Max-Age), so few are needed.
    preflights: SlidingWindow = field(
        default_factory=lambda: SlidingWindow(60, timedelta(minutes=1))
    )
    # Per business: AI drafts for unusual online requests cost money.
    drafts: SlidingWindow = field(default_factory=lambda: SlidingWindow(20, timedelta(hours=1)))
