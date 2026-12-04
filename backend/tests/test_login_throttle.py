from datetime import UTC, datetime, timedelta

from ridedesk.login_throttle import LoginThrottle

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
KEYS = ("email:owner@example.com", "ip:203.0.113.7")


def fail(throttle: LoginThrottle, times: int, keys: tuple[str, ...] = KEYS) -> None:
    for i in range(times):
        throttle.record_failure(keys, NOW + timedelta(seconds=i))


def test_a_key_is_blocked_once_it_reaches_the_limit() -> None:
    throttle = LoginThrottle(max_failures=3, window=timedelta(minutes=15))
    fail(throttle, 2)
    assert throttle.retry_after(KEYS, NOW + timedelta(seconds=2)) is None

    fail(throttle, 1)

    # Blocked until the oldest failure leaves the 15 minute window.
    assert throttle.retry_after(KEYS, NOW + timedelta(seconds=3)) == 15 * 60 - 3


def test_the_window_slides() -> None:
    throttle = LoginThrottle(max_failures=3, window=timedelta(minutes=15))
    fail(throttle, 3)

    assert throttle.retry_after(KEYS, NOW + timedelta(minutes=15, seconds=1)) is None


def test_email_and_ip_are_counted_apart() -> None:
    throttle = LoginThrottle(max_failures=3, window=timedelta(minutes=15))
    # Three different emails from one address: the address is blocked, for any email.
    for email in ("a", "b", "c"):
        throttle.record_failure((f"email:{email}", "ip:203.0.113.7"), NOW)

    assert throttle.retry_after(("email:d", "ip:203.0.113.7"), NOW) is not None
    assert throttle.retry_after(("email:a", "ip:198.51.100.1"), NOW) is None


def test_clearing_forgets_the_failures() -> None:
    throttle = LoginThrottle(max_failures=3, window=timedelta(minutes=15))
    fail(throttle, 3)

    throttle.clear(KEYS)

    assert throttle.retry_after(KEYS, NOW) is None
