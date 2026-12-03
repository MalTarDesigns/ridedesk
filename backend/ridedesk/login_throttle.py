"""Slow down password guessing: failed logins per email and per address.

The counts live in this process's memory, so each server process counts on
its own and a restart forgets them. That is enough for one small instance.
With several instances (S-18), keep the count low or move it to the database.
"""

import math
import threading
from collections import deque
from collections.abc import Iterable
from datetime import datetime, timedelta

# Past this many tracked keys, sweep out the ones with no recent failures, so a
# flood of made-up emails cannot grow memory without bound.
_SWEEP_AT = 10_000


class LoginThrottle:
    """Failed logins per key within a sliding window."""

    def __init__(self, max_failures: int = 10, window: timedelta = timedelta(minutes=15)) -> None:
        self.max_failures = max_failures
        self.window = window
        self._failures: dict[str, deque[datetime]] = {}
        # Login runs in FastAPI's thread pool, so calls can overlap.
        self._lock = threading.Lock()

    def retry_after(self, keys: Iterable[str], now: datetime) -> int | None:
        """Seconds until every key may try again, or None when none is blocked."""
        wait = 0.0
        with self._lock:
            for key in keys:
                failures = self._recent(key, now)
                if len(failures) >= self.max_failures:
                    wait = max(wait, (failures[0] + self.window - now).total_seconds())
        return math.ceil(wait) if wait > 0 else None

    def record_failure(self, keys: Iterable[str], now: datetime) -> None:
        with self._lock:
            if len(self._failures) > _SWEEP_AT:
                for key in list(self._failures):
                    self._recent(key, now)
            for key in keys:
                self._failures.setdefault(key, deque()).append(now)

    def clear(self, keys: Iterable[str]) -> None:
        with self._lock:
            for key in keys:
                self._failures.pop(key, None)

    def _recent(self, key: str, now: datetime) -> deque[datetime]:
        """The key's failures inside the window, dropping older ones (and empty keys)."""
        failures = self._failures.get(key, deque())
        while failures and failures[0] <= now - self.window:
            failures.popleft()
        if not failures:
            self._failures.pop(key, None)
        return failures
