"""The Stripe webhook marks a booking paid, once, and only for what was expected (S-13.AC-2).

Every event here is a fixture signed with a test secret the way Stripe signs
(https://docs.stripe.com/webhooks, "Verify signatures manually"): an HMAC-SHA256
of "<timestamp>.<raw body>", sent as `Stripe-Signature: t=...,v1=...`. The app
checks it with the Stripe SDK, so nothing calls Stripe (S-13.AC-4).
"""

import hashlib
import hmac
import json
import time
import uuid
from typing import Any

import pytest
from pydantic import SecretStr

from tests.api_helpers import Api
from tests.test_bookings_api import book

SECRET = "whsec_test_ridedesk"  # noqa: S105  (a test fixture, not a secret)
URL = "/v1/webhooks/stripe"
CARD = {
    "key": "card",
    "kind": "automatic",
    "display_name": "Card",
    "instructions": "Pay online.",
    "deposit_percent": "25",
    "enabled": True,
}
CASH = {
    "key": "cash",
    "kind": "manual",
    "display_name": "Cash",
    "instructions": "Pay the driver.",
    "enabled": True,
}


@pytest.fixture
def stripe_api(api: Api) -> Api:
    """The test app with a Stripe webhook signing secret set."""
    settings = api.app.state.settings
    api.app.state.settings = settings.model_copy(
        update={"stripe_webhook_secret": SecretStr(SECRET)}
    )
    return api


def signature(payload: bytes, secret: str = SECRET, at: int | None = None) -> str:
    timestamp = int(time.time()) if at is None else at
    signed = f"{timestamp}.".encode() + payload
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def checkout_completed(
    business: uuid.UUID,
    booking: str,
    *,
    event_id: str | None = None,
    amount_total: int = 14400,
    currency: str = "usd",
    payment_status: str = "paid",
    metadata: dict[str, str] | None = None,
) -> dict[str, Any]:
    """A `checkout.session.completed` event for a link RideDesk made for 144.00."""
    return {
        "id": event_id or f"evt_test_{uuid.uuid4().hex}",
        "object": "event",
        "api_version": "2026-11-18.endive",
        "created": int(time.time()),
        "livemode": False,
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": "cs_test_a1b2c3",
                "object": "checkout.session",
                "amount_total": amount_total,
                "currency": currency,
                "payment_status": payment_status,
                "payment_link": "plink_test_1",
                "metadata": {
                    "business_id": str(business),
                    "booking_id": booking,
                    "method": "card",
                    "amount": "144.00",
                    "currency": "USD",
                    "reference": "ABCD1234",
                    **(metadata or {}),
                },
            }
        },
    }


def deliver(api: Api, event: dict[str, Any], *, sign: str | None = None, **headers: str) -> Any:
    payload = json.dumps(event).encode()
    return api.client.post(
        URL,
        content=payload,
        headers={
            "Content-Type": "application/json",
            "Stripe-Signature": sign if sign is not None else signature(payload),
            **headers,
        },
    )


def business_with_booking(api: Api) -> tuple[uuid.UUID, str]:
    business = api.business(overrides={"payment_methods": [CASH, CARD]})
    response = book(api, business)
    assert response.json()["estimate"]["total"] == "144.00"
    return business, api.requested_id(business, response)


def payment_summary(api: Api, business: uuid.UUID, booking: str) -> Any:
    api.log_in_as_owner(business)
    response = api.client.get(f"/v1/businesses/{business}/bookings/{booking}/payments")
    assert response.status_code == 200
    return response.json()


def test_a_paid_checkout_marks_the_booking_paid(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)

    response = deliver(stripe_api, checkout_completed(business, booking))

    assert response.status_code == 200
    assert response.json() == {"recorded": True, "detail": "payment recorded"}
    summary = payment_summary(stripe_api, business, booking)
    assert summary["status"] == "paid_in_full"
    [payment] = summary["payments"]
    assert (payment["method"], payment["amount"]) == ("card", "144.00")
    assert payment["note"] == "Stripe checkout cs_test_a1b2c3"


def test_a_deposit_link_paid_leaves_the_balance_due(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)
    event = checkout_completed(business, booking, amount_total=3600, metadata={"amount": "36.00"})

    assert deliver(stripe_api, event).json()["recorded"] is True

    summary = payment_summary(stripe_api, business, booking)
    assert (summary["status"], summary["paid"], summary["balance"]) == (
        "deposit_paid",
        "36.00",
        "108.00",
    )


def test_a_replayed_event_is_recorded_once(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)
    event = checkout_completed(business, booking, event_id="evt_test_replayed")

    first = deliver(stripe_api, event)
    replay = deliver(stripe_api, event)  # signed again, as Stripe does on a retry

    assert first.json()["recorded"] is True
    assert replay.status_code == 200
    assert replay.json() == {"recorded": False, "detail": "event already recorded"}
    assert len(payment_summary(stripe_api, business, booking)["payments"]) == 1


@pytest.mark.parametrize(
    "sign",
    [
        pytest.param("", id="missing"),
        pytest.param("t=1,v1=0000", id="garbage"),
        pytest.param("wrong secret", id="wrong-secret"),
        pytest.param("stale", id="older-than-five-minutes"),
    ],
)
def test_an_unverified_event_is_refused_and_records_nothing(stripe_api: Api, sign: str) -> None:
    business, booking = business_with_booking(stripe_api)
    event = checkout_completed(business, booking)
    payload = json.dumps(event).encode()
    header = {
        "wrong secret": signature(payload, secret="whsec_someone_else"),  # noqa: S106
        "stale": signature(payload, at=int(time.time()) - 600),
    }.get(sign, sign)

    response = deliver(stripe_api, event, sign=header)

    assert response.status_code == 400
    assert payment_summary(stripe_api, business, booking)["payments"] == []


def test_a_body_changed_after_signing_is_refused(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)
    signed = json.dumps(checkout_completed(business, booking)).encode()
    sent = signed.replace(b'"amount_total": 14400', b'"amount_total": 100')

    response = stripe_api.client.post(
        URL, content=sent, headers={"Stripe-Signature": signature(signed)}
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"amount_total": 100}, id="amount-not-the-links"),
        pytest.param({"currency": "eur"}, id="currency-not-the-links"),
        pytest.param(
            {"currency": "eur", "metadata": {"currency": "EUR"}}, id="currency-not-the-business"
        ),
        pytest.param({"payment_status": "unpaid"}, id="not-paid"),
        pytest.param({"metadata": {"booking_id": str(uuid.uuid4())}}, id="unknown-booking"),
        pytest.param({"metadata": {"booking_id": "not-a-uuid"}}, id="bad-booking-id"),
        pytest.param({"metadata": {"method": "bitcoin"}}, id="method-not-configured"),
        pytest.param({"metadata": {"amount": "lots"}}, id="bad-amount"),
    ],
)
def test_a_payment_that_was_not_expected_is_acknowledged_but_not_recorded(
    stripe_api: Api, changes: dict[str, Any]
) -> None:
    business, booking = business_with_booking(stripe_api)

    response = deliver(stripe_api, checkout_completed(business, booking, **changes))

    assert response.status_code == 200  # verified, so Stripe should not retry it
    assert response.json()["recorded"] is False
    assert payment_summary(stripe_api, business, booking)["payments"] == []


def test_metadata_naming_another_business_records_nothing_for_either(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)
    other, _ = business_with_booking(stripe_api)

    event = checkout_completed(other, booking)  # the booking is not the other business's
    response = deliver(stripe_api, event)

    assert response.json() == {"recorded": False, "detail": "booking not found for business"}
    assert payment_summary(stripe_api, business, booking)["payments"] == []


def test_other_event_types_are_acknowledged_and_ignored(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)
    event = checkout_completed(business, booking)
    event["type"] = "payment_intent.created"

    response = deliver(stripe_api, event)

    assert response.json() == {"recorded": False, "detail": "event type not handled"}


def test_without_a_signing_secret_the_webhook_is_unavailable(api: Api) -> None:
    business, booking = business_with_booking(api)

    response = deliver(api, checkout_completed(business, booking))

    assert response.status_code == 503


def test_the_webhook_ignores_the_owner_origin_check_and_session_cookie(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)
    stripe_api.log_in_as_owner(business)  # a cookie is now sent with every request

    foreign = deliver(
        stripe_api, checkout_completed(business, booking), origin="https://elsewhere.example"
    )
    unsigned = deliver(stripe_api, checkout_completed(business, booking), sign="")

    assert foreign.json()["recorded"] is True  # signed, so the foreign Origin does not matter
    assert unsigned.status_code == 400  # the owner's cookie is no credential here


def test_the_webhook_is_outside_the_public_rate_limits_and_body_cap(stripe_api: Api) -> None:
    business, booking = business_with_booking(stripe_api)
    # More deliveries than the public booking limit (5 per address), the last
    # one larger than the public body cap (32 KiB). Stripe sends from a few
    # addresses and events can be large, so neither applies here.
    events = [checkout_completed(business, booking, payment_status="unpaid") for _ in range(6)]
    big = checkout_completed(business, booking)
    big["data"]["object"]["custom_text"] = {"submit": {"message": "x" * 40_000}}

    answers = [deliver(stripe_api, event) for event in [*events, big]]

    assert [answer.status_code for answer in answers] == [200] * 7
    assert answers[-1].json() == {"recorded": True, "detail": "payment recorded"}
