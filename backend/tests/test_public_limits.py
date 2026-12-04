"""Abuse controls on the public widget routes: rate limits, a body size cap,
a daily cap per business, a honeypot and a cap on AI drafts."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from ridedesk.api.public_routes import MAX_PUBLIC_BODY, OriginCache
from ridedesk.rate_limit import PublicLimits, SlidingWindow
from tests.api_helpers import Api, local_noon
from tests.test_suggestions import UNUSUAL

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def quote_body() -> dict[str, Any]:
    return {"vehicle_class": "sedan", "pickup": "1 Main St", "pickup_at": local_noon(), "hours": 3}


def booking_body(**extra: Any) -> dict[str, Any]:
    fields = {"name": "Ada", "email": "ada@example.com", **quote_body(), "passengers": 2}
    return {"fields": fields, **extra}


def quote(api: Api, business: uuid.UUID) -> Any:
    return api.client.post(f"/v1/businesses/{business}/quotes", json=quote_body())


def book(api: Api, business: uuid.UUID, **extra: Any) -> Any:
    return api.client.post(f"/v1/businesses/{business}/bookings", json=booking_body(**extra))


# The limiter itself


def test_a_sliding_window_allows_the_limit_then_says_how_long_to_wait() -> None:
    window = SlidingWindow(limit=2, window=timedelta(minutes=1))

    assert window.take("ip:1", NOW) is None
    assert window.take("ip:1", NOW + timedelta(seconds=10)) is None
    assert window.take("ip:1", NOW + timedelta(seconds=20)) == 40
    # Another key has its own count.
    assert window.take("ip:2", NOW + timedelta(seconds=20)) is None
    # Once the first hit is a minute old there is room again.
    assert window.take("ip:1", NOW + timedelta(seconds=60)) is None


def test_a_refused_hit_is_not_counted() -> None:
    window = SlidingWindow(limit=1, window=timedelta(minutes=1))
    window.take("k", NOW)

    for second in range(1, 50):
        assert window.take("k", NOW + timedelta(seconds=second)) is not None

    assert window.take("k", NOW + timedelta(seconds=60)) is None


def test_allowed_origins_are_reloaded_after_the_ttl() -> None:
    clock = [0.0]
    cache = OriginCache(ttl_seconds=60, clock=lambda: clock[0])
    loads: list[str] = []

    def load(key: str) -> frozenset[str]:
        loads.append(key)
        return frozenset({f"https://{len(loads)}.example"})

    assert cache.get("b1", load) == {"https://1.example"}
    clock[0] = 59
    assert cache.get("b1", load) == {"https://1.example"}
    clock[0] = 61
    assert cache.get("b1", load) == {"https://2.example"}


# Rate limits on the routes


def test_quotes_are_limited_per_address(api: Api) -> None:
    business = api.business()
    api.app.state.public_limits = PublicLimits(quotes=SlidingWindow(2, timedelta(minutes=1)))

    responses = [quote(api, business) for _ in range(3)]

    assert [r.status_code for r in responses] == [200, 200, 429]
    assert int(responses[2].headers["retry-after"]) > 0


def test_behind_a_proxy_the_real_client_is_limited_and_spoofed_entries_are_ignored(
    api: Api,
) -> None:
    # As on Cloud Run: one front end appends the address it saw. Every request
    # comes from the same proxy peer, with a different made-up first entry.
    api.app.state.settings = api.app.state.settings.model_copy(update={"trusted_proxy_hops": 1})
    business = api.business()
    api.app.state.public_limits = PublicLimits(quotes=SlidingWindow(2, timedelta(minutes=1)))

    def quote_from(forwarded: str) -> int:
        response = api.client.post(
            f"/v1/businesses/{business}/quotes",
            json=quote_body(),
            headers={"X-Forwarded-For": forwarded},
        )
        return int(response.status_code)

    same_client = [quote_from(f"10.9.9.{i}, 203.0.113.7") for i in range(3)]
    other_client = quote_from("203.0.113.8")

    assert same_client == [200, 200, 429]
    # The proxy's own address is not what is counted, so another client is unaffected.
    assert other_client == 200


def test_customer_bookings_are_limited_per_address(api: Api) -> None:
    business = api.business()
    api.app.state.public_limits = PublicLimits(bookings=SlidingWindow(2, timedelta(minutes=10)))

    responses = [book(api, business) for _ in range(3)]

    assert [r.status_code for r in responses] == [201, 201, 429]
    assert int(responses[2].headers["retry-after"]) > 0
    assert len(api.bookings(business)) == 2


def test_the_default_limits_match_the_documented_ones() -> None:
    limits = PublicLimits()

    assert (limits.quotes.limit, limits.quotes.window) == (30, timedelta(minutes=1))
    assert (limits.bookings.limit, limits.bookings.window) == (5, timedelta(minutes=10))
    assert (limits.preflights.limit, limits.preflights.window) == (60, timedelta(minutes=1))
    assert (limits.drafts.limit, limits.drafts.window) == (20, timedelta(hours=1))


def test_the_owner_is_not_limited_on_his_own_business(api: Api) -> None:
    business = api.business()
    api.log_in_as_owner(business)
    api.app.state.public_limits = PublicLimits(
        quotes=SlidingWindow(1, timedelta(minutes=1)),
        bookings=SlidingWindow(1, timedelta(minutes=10)),
    )

    assert [quote(api, business).status_code for _ in range(3)] == [200, 200, 200]
    assert [book(api, business).status_code for _ in range(3)] == [201, 201, 201]


def test_preflights_are_limited_per_address(api: Api) -> None:
    business = api.business(overrides={"widget": {"allowed_origins": ["https://site.example"]}})
    api.app.state.public_limits = PublicLimits(preflights=SlidingWindow(1, timedelta(minutes=1)))
    headers = {"Origin": "https://site.example", "Access-Control-Request-Method": "POST"}

    first = api.client.options(f"/v1/businesses/{business}/quotes", headers=headers)
    second = api.client.options(f"/v1/businesses/{business}/quotes", headers=headers)

    assert first.status_code == 204
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) > 0


def test_a_business_takes_a_capped_number_of_online_requests_a_day(api: Api) -> None:
    business = api.business(overrides={"widget": {"daily_booking_limit": 2}})

    responses = [book(api, business) for _ in range(3)]

    assert [r.status_code for r in responses] == [201, 201, 429]
    assert int(responses[2].headers["retry-after"]) > 0
    assert "not taking more online requests" in responses[2].json()["detail"]
    # The owner's own phone bookings do not count and are not capped.
    api.log_in_as_owner(business)
    assert book(api, business, source="phone").status_code == 201


def test_the_daily_cap_defaults_to_200() -> None:
    from ridedesk.config.schema import Widget

    assert Widget().daily_booking_limit == 200


# Body size


def test_a_public_body_over_the_cap_is_refused(api: Api) -> None:
    business = api.business()
    body = booking_body()
    body["fields"]["notes"] = "x" * MAX_PUBLIC_BODY

    response = api.client.post(f"/v1/businesses/{business}/bookings", json=body)

    assert response.status_code == 413
    assert api.bookings(business) == []


def test_a_public_post_without_a_length_is_refused(api: Api) -> None:
    business = api.business()

    def chunks() -> Any:
        yield b'{"fields": {}}'

    response = api.client.post(
        f"/v1/businesses/{business}/quotes",
        content=chunks(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 411


# Honeypot


def test_a_filled_honeypot_gets_a_receipt_and_stores_nothing(api: Api) -> None:
    business = api.business()

    response = book(api, business, website="https://spam.example")

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"booking_number", "status", "estimate"}
    assert len(body["booking_number"]) == 8
    assert api.bookings(business) == []


def test_an_empty_honeypot_books_as_usual(api: Api) -> None:
    business = api.business()

    assert book(api, business, website="").status_code == 201
    assert len(api.bookings(business)) == 1


# AI drafts


def test_ai_drafts_are_capped_per_business(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    business = api.business(overrides={**UNUSUAL, "widget": {"daily_booking_limit": 50}})
    api.app.state.public_limits = PublicLimits(drafts=SlidingWindow(1, timedelta(hours=1)))
    drafted: list[object] = []
    monkeypatch.setattr(
        "ridedesk.api.v1.bookings.draft_suggestion", lambda *args: drafted.append(args)
    )

    for _ in range(3):
        response = book(api, business, fields={**booking_body()["fields"], "passengers": 9})
        assert response.status_code == 201, response.text

    assert len(drafted) == 1
    statuses = sorted((b.ai_suggestion or {}).get("status", "none") for b in api.bookings(business))
    assert statuses == ["none", "unavailable", "unavailable"]
