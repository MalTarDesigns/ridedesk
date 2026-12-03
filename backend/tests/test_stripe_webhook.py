"""The Stripe webhook records payments and refunds once, and only what was expected (S-13.AC-2).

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
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.models import Booking, BookingStatus, OnlinePaymentLink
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


class Ride:
    """A business with cash and card, one booking of 144.00 and the card link it was sent."""

    def __init__(self, api: Api, amount: str = "144.00") -> None:
        self.business = api.business(overrides={"payment_methods": [CASH, CARD]})
        response = book(api, self.business)
        assert response.json()["estimate"]["total"] == "144.00"
        self.booking = api.requested_id(self.business, response)
        self.link = f"plink_test_{uuid.uuid4().hex[:12]}"
        self.payment_intent = f"pi_test_{uuid.uuid4().hex[:12]}"
        self.amount = Decimal(amount)
        with Session(api.engine) as session:
            session.add(
                OnlinePaymentLink(
                    business_id=self.business,
                    booking_id=uuid.UUID(self.booking),
                    method="card",
                    provider_reference=self.link,
                    amount=self.amount,
                    currency="USD",
                )
            )
            session.commit()


def event(kind: str, data: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "id": f"evt_test_{uuid.uuid4().hex}",
        "object": "event",
        "api_version": "2026-11-18.endive",
        "created": int(time.time()),
        "livemode": False,
        "type": kind,
        "data": {"object": data},
        **changes,
    }


def checkout_completed(
    ride: Ride,
    *,
    session_id: str = "cs_test_a1b2c3",
    amount_total: int | None = None,
    currency: str = "usd",
    payment_status: str = "paid",
    metadata: dict[str, str] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    """A `checkout.session.completed` event for the ride's link."""
    return event(
        "checkout.session.completed",
        {
            "id": session_id,
            "object": "checkout.session",
            "amount_total": int(ride.amount * 100) if amount_total is None else amount_total,
            "currency": currency,
            "payment_status": payment_status,
            "payment_link": ride.link,
            "payment_intent": ride.payment_intent,
            "metadata": {
                "business_id": str(ride.business),
                "booking_id": ride.booking,
                "method": "card",
                "amount": str(ride.amount),
                "currency": "USD",
                "reference": "ABCD1234",
                **(metadata or {}),
            },
        },
        **changes,
    )


def refund_event(
    ride: Ride, refund_id: str, amount: int, status: str = "succeeded", kind: str = "refund.created"
) -> dict[str, Any]:
    return event(
        kind,
        {
            "id": refund_id,
            "object": "refund",
            "amount": amount,
            "currency": "usd",
            "payment_intent": ride.payment_intent,
            "status": status,
        },
    )


def dispute_event(ride: Ride, dispute_id: str = "du_test_1") -> dict[str, Any]:
    return event(
        "charge.dispute.created",
        {
            "id": dispute_id,
            "object": "dispute",
            "amount": int(ride.amount * 100),
            "currency": "usd",
            "payment_intent": ride.payment_intent,
            "reason": "fraudulent",
            "status": "needs_response",
        },
    )


def deliver(api: Api, body: dict[str, Any], *, sign: str | None = None, **headers: str) -> Any:
    payload = json.dumps(body).encode()
    return api.client.post(
        URL,
        content=payload,
        headers={
            "Content-Type": "application/json",
            "Stripe-Signature": sign if sign is not None else signature(payload),
            **headers,
        },
    )


def payment_summary(api: Api, ride: Ride) -> Any:
    api.log_in_as_owner(ride.business)
    response = api.client.get(f"/v1/businesses/{ride.business}/bookings/{ride.booking}/payments")
    assert response.status_code == 200
    return response.json()


def stored_booking(api: Api, ride: Ride) -> Booking:
    with Session(api.engine) as session:
        return session.get_one(Booking, uuid.UUID(ride.booking))


def flag_keys(api: Api, ride: Ride) -> list[str]:
    return [flag["key"] for flag in stored_booking(api, ride).flags]


# ---- checkout.session.completed ----


def test_a_paid_checkout_marks_the_booking_paid(stripe_api: Api) -> None:
    ride = Ride(stripe_api)

    response = deliver(stripe_api, checkout_completed(ride))

    assert response.status_code == 200
    assert response.json() == {"recorded": True, "detail": "payment recorded"}
    summary = payment_summary(stripe_api, ride)
    assert summary["status"] == "paid_in_full"
    [payment] = summary["payments"]
    assert (payment["method"], payment["amount"]) == ("card", "144.00")
    assert payment["note"].startswith("Stripe checkout cs_test_a1b2c3 (event evt_test_")


def test_paying_the_deposit_link_is_deposit_paid(stripe_api: Api) -> None:
    ride = Ride(stripe_api, amount="36.00")  # the card method's 25% of 144.00

    assert deliver(stripe_api, checkout_completed(ride)).json()["recorded"] is True

    summary = payment_summary(stripe_api, ride)
    assert (summary["status"], summary["paid"], summary["balance"]) == (
        "deposit_paid",
        "36.00",
        "108.00",
    )


def test_a_replayed_event_is_recorded_once(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    body = checkout_completed(ride)

    first = deliver(stripe_api, body)
    replay = deliver(stripe_api, body)  # signed again, as Stripe does on a retry

    assert first.json()["recorded"] is True
    assert replay.json() == {"recorded": False, "detail": "already recorded"}
    assert len(payment_summary(stripe_api, ride)["payments"]) == 1


def test_two_events_for_one_checkout_session_are_recorded_once(stripe_api: Api) -> None:
    # Stripe can send two Event objects for one change; the session id is the key.
    ride = Ride(stripe_api)

    first = deliver(stripe_api, checkout_completed(ride, session_id="cs_test_twice"))
    second = deliver(stripe_api, checkout_completed(ride, session_id="cs_test_twice"))

    assert first.json()["recorded"] is True
    assert second.json() == {"recorded": False, "detail": "already recorded"}
    assert len(payment_summary(stripe_api, ride)["payments"]) == 1


def test_the_link_is_marked_with_the_payment_it_took(stripe_api: Api) -> None:
    ride = Ride(stripe_api)

    deliver(stripe_api, checkout_completed(ride))

    with Session(stripe_api.engine) as session:
        query = select(OnlinePaymentLink).where(OnlinePaymentLink.provider_reference == ride.link)
        link = session.scalars(query).one()
    assert link.provider_payment_id == ride.payment_intent


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"payment_status": "unpaid"}, id="not-paid"),
        pytest.param({"metadata": {"booking_id": str(uuid.uuid4())}}, id="metadata-not-the-links"),
        pytest.param({"metadata": {"booking_id": "not-a-uuid"}}, id="bad-booking-id"),
        pytest.param({"metadata": {"business_id": str(uuid.uuid4())}}, id="other-business"),
    ],
)
def test_a_checkout_that_is_not_ours_is_acknowledged_and_ignored(
    stripe_api: Api, changes: dict[str, Any]
) -> None:
    ride = Ride(stripe_api)

    response = deliver(stripe_api, checkout_completed(ride, **changes))

    assert response.status_code == 200  # verified, so Stripe should not retry it
    assert response.json()["recorded"] is False
    assert payment_summary(stripe_api, ride)["payments"] == []
    assert flag_keys(stripe_api, ride) == []


def test_a_checkout_for_a_link_ridedesk_never_made_is_ignored(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    body = checkout_completed(ride)
    body["data"]["object"]["payment_link"] = "plink_test_someone_elses"

    response = deliver(stripe_api, body)

    assert response.json() == {"recorded": False, "detail": "link not made by RideDesk"}


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"amount_total": 100}, id="amount-not-the-links"),
        pytest.param({"currency": "eur"}, id="currency-not-the-links"),
    ],
)
def test_a_paid_checkout_that_does_not_match_its_link_is_flagged_for_the_owner(
    stripe_api: Api, changes: dict[str, Any]
) -> None:
    ride = Ride(stripe_api)

    response = deliver(stripe_api, checkout_completed(ride, **changes))

    assert response.json()["recorded"] is False
    assert payment_summary(stripe_api, ride)["payments"] == []
    [flag] = stored_booking(stripe_api, ride).flags
    assert flag["key"] == "payment_unrecorded"
    assert "cs_test_a1b2c3" in flag["reason"]


def test_a_payment_on_a_cancelled_booking_is_flagged_not_recorded(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    with Session(stripe_api.engine) as session:
        session.get_one(Booking, uuid.UUID(ride.booking)).status = BookingStatus.CANCELLED
        session.commit()

    first = deliver(stripe_api, checkout_completed(ride))
    replay = deliver(stripe_api, checkout_completed(ride))

    assert first.json()["recorded"] is False
    assert replay.json()["recorded"] is False
    [flag] = stored_booking(stripe_api, ride).flags  # flagged once, not per delivery
    assert flag["key"] == "payment_unrecorded"
    assert "USD 144.00" in flag["reason"]
    assert "cancelled" in flag["reason"]


def test_the_flag_shows_on_the_owners_booking(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    deliver(stripe_api, checkout_completed(ride, amount_total=100))
    stripe_api.log_in_as_owner(ride.business)

    booking = stripe_api.client.get(f"/v1/businesses/{ride.business}/bookings/{ride.booking}")

    assert [flag["key"] for flag in booking.json()["flags"]] == ["payment_unrecorded"]


# ---- refunds and disputes ----


def test_a_stripe_refund_is_recorded_once_as_a_refund_row(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    deliver(stripe_api, checkout_completed(ride))

    first = deliver(stripe_api, refund_event(ride, "re_test_1", 4400))
    updated = deliver(stripe_api, refund_event(ride, "re_test_1", 4400, kind="refund.updated"))

    assert first.json() == {"recorded": True, "detail": "refund recorded"}
    assert updated.json() == {"recorded": False, "detail": "already recorded"}
    summary = payment_summary(stripe_api, ride)
    assert summary["paid"] == "100.00"
    refund = summary["payments"][0]
    assert (refund["kind"], refund["method"], refund["amount"]) == ("refund", "card", "44.00")


def test_a_pending_refund_waits_for_its_update(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    deliver(stripe_api, checkout_completed(ride))

    pending = deliver(stripe_api, refund_event(ride, "re_test_2", 14400, status="pending"))
    done = deliver(stripe_api, refund_event(ride, "re_test_2", 14400, kind="refund.updated"))

    assert pending.json()["recorded"] is False
    assert done.json()["recorded"] is True
    assert payment_summary(stripe_api, ride)["status"] == "refunded"


def test_a_refund_larger_than_what_is_recorded_is_flagged(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    deliver(stripe_api, checkout_completed(ride))
    stripe_api.log_in_as_owner(ride.business)
    # The owner already recorded the money going back, then refunds in Stripe too.
    payments_url = f"/v1/businesses/{ride.business}/bookings/{ride.booking}/payments"
    owner = {
        "kind": "refund",
        "method": "card",
        "amount": "144.00",
        "idempotency_key": str(uuid.uuid4()),
    }
    assert stripe_api.client.post(payments_url, json=owner).status_code == 201

    response = deliver(stripe_api, refund_event(ride, "re_test_3", 14400))

    assert response.json()["recorded"] is False
    assert flag_keys(stripe_api, ride) == ["payment_unrecorded"]


def test_a_dispute_flags_the_booking_and_records_nothing(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    deliver(stripe_api, checkout_completed(ride))

    first = deliver(stripe_api, dispute_event(ride))
    replay = deliver(stripe_api, dispute_event(ride))

    assert first.json() == {"recorded": False, "detail": "dispute flagged"}
    assert replay.status_code == 200
    [flag] = stored_booking(stripe_api, ride).flags
    assert flag["key"] == "payment_disputed"
    assert "du_test_1" in flag["reason"]
    assert len(payment_summary(stripe_api, ride)["payments"]) == 1


def test_a_refund_or_dispute_for_a_payment_ridedesk_never_took_is_ignored(stripe_api: Api) -> None:
    ride = Ride(stripe_api)  # its checkout never arrived, so no payment id on the link

    refund = deliver(stripe_api, refund_event(ride, "re_test_4", 100))
    dispute = deliver(stripe_api, dispute_event(ride))

    assert refund.json() == {"recorded": False, "detail": "payment not taken by RideDesk"}
    assert dispute.json() == {"recorded": False, "detail": "payment not taken by RideDesk"}


# ---- what is checked before anything is read ----


@pytest.mark.parametrize(
    "sign",
    [
        pytest.param("t=1,v1=0000", id="garbage"),
        pytest.param("wrong secret", id="wrong-secret"),
        pytest.param("stale", id="older-than-five-minutes"),
    ],
)
def test_an_unverified_event_is_refused_and_records_nothing(stripe_api: Api, sign: str) -> None:
    ride = Ride(stripe_api)
    body = checkout_completed(ride)
    payload = json.dumps(body).encode()
    header = {
        "wrong secret": signature(payload, secret="whsec_someone_else"),  # noqa: S106
        "stale": signature(payload, at=int(time.time()) - 600),
    }.get(sign, sign)

    response = deliver(stripe_api, body, sign=header)

    assert response.status_code == 400
    assert payment_summary(stripe_api, ride)["payments"] == []


@pytest.mark.parametrize(
    "header",
    [
        pytest.param("", id="missing"),
        pytest.param("v1=abc", id="no-timestamp"),
        pytest.param("t=123", id="no-signature"),
        pytest.param("t=abc,v1=def", id="timestamp-not-a-number"),
    ],
)
def test_an_unsigned_body_is_refused_before_it_is_read(stripe_api: Api, header: str) -> None:
    ride = Ride(stripe_api)

    response = deliver(stripe_api, checkout_completed(ride), sign=header)

    assert response.status_code == 400
    assert response.json()["detail"] == "Missing or malformed Stripe-Signature header"


def test_a_body_larger_than_256_kib_is_refused(stripe_api: Api) -> None:
    payload = b'{"pad": "' + b"x" * (256 * 1024) + b'"}'

    response = stripe_api.client.post(
        URL, content=payload, headers={"Stripe-Signature": signature(payload)}
    )

    assert response.status_code == 413


def test_a_streamed_body_without_a_length_is_capped_too(stripe_api: Api) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(300):
            yield b"x" * 1024

    response = stripe_api.client.post(
        URL, content=chunks(), headers={"Stripe-Signature": "t=1,v1=abc"}
    )

    assert response.status_code == 413


def test_a_body_changed_after_signing_is_refused(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    signed = json.dumps(checkout_completed(ride)).encode()
    sent = signed.replace(b'"amount_total": 14400', b'"amount_total": 100')

    response = stripe_api.client.post(
        URL, content=sent, headers={"Stripe-Signature": signature(signed)}
    )

    assert response.status_code == 400


def test_a_live_mode_event_is_ignored_outside_production(stripe_api: Api) -> None:
    ride = Ride(stripe_api)

    response = deliver(stripe_api, checkout_completed(ride, livemode=True))

    assert response.json() == {"recorded": False, "detail": "live-mode event outside production"}
    assert payment_summary(stripe_api, ride)["payments"] == []


def test_other_event_types_are_acknowledged_and_ignored(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    body = checkout_completed(ride)
    body["type"] = "payment_intent.created"

    response = deliver(stripe_api, body)

    assert response.json() == {"recorded": False, "detail": "event type not handled"}


def test_without_a_signing_secret_the_webhook_is_unavailable(api: Api) -> None:
    ride = Ride(api)

    response = deliver(api, checkout_completed(ride))

    assert response.status_code == 503


def test_the_webhook_ignores_the_owner_origin_check_and_session_cookie(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    stripe_api.log_in_as_owner(ride.business)  # a cookie is now sent with every request

    foreign = deliver(stripe_api, checkout_completed(ride), origin="https://elsewhere.example")
    unsigned = deliver(stripe_api, checkout_completed(ride, session_id="cs_test_2"), sign="")

    assert foreign.json()["recorded"] is True  # signed, so the foreign Origin does not matter
    assert unsigned.status_code == 400  # the owner's cookie is no credential here


def test_the_webhook_is_outside_the_public_rate_limits_and_body_cap(stripe_api: Api) -> None:
    ride = Ride(stripe_api)
    # More deliveries than the public booking limit (5 per address), the last
    # one larger than the public body cap (32 KiB). Stripe sends from a few
    # addresses and events can be large, so neither applies here.
    bodies = [checkout_completed(ride, payment_status="unpaid") for _ in range(6)]
    big = checkout_completed(ride)
    big["data"]["object"]["custom_text"] = {"submit": {"message": "x" * 40_000}}

    answers = [deliver(stripe_api, body) for body in [*bodies, big]]

    assert [answer.status_code for answer in answers] == [200] * 7
    assert answers[-1].json() == {"recorded": True, "detail": "payment recorded"}
