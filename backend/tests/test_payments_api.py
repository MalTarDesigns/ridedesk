"""The owner's payment summary and one-tap mark paid (S-12.AC-3)."""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.orm import Session

from ridedesk.models import Booking, BookingStatus, Payment, PaymentKind
from tests.api_helpers import Api
from tests.test_bookings_api import FIELDS, book

METHODS = [
    {
        "key": "zelle",
        "kind": "manual",
        "display_name": "Zelle",
        "instructions": "Send it by Zelle.",
        "handle": "pay@example.com",
        "deposit_percent": "25",
        "instant": True,
        "enabled": True,
    },
    {
        "key": "check",
        "kind": "manual",
        "display_name": "Check",
        "instructions": "Mail a check.",
        "enabled": False,
    },
    {
        "key": "cash",
        "kind": "manual",
        "display_name": "Cash",
        "instructions": "Pay the driver.",
        "enabled": True,
    },
]


def payments_url(business: uuid.UUID, booking_id: Any) -> str:
    return f"/v1/businesses/{business}/bookings/{booking_id}/payments"


def owner_with_booking(api: Api) -> tuple[uuid.UUID, str]:
    """A logged-in owner with Zelle, check (off) and cash, and one booking of 144.00."""
    business = api.business(overrides={"payment_methods": METHODS})
    response = book(api, business)
    assert response.json()["estimate"]["total"] == "144.00"
    booking_id = api.requested_id(business, response)
    api.log_in_as_owner(business)
    return business, booking_id


def mark(api: Api, business: uuid.UUID, booking_id: str, **body: Any) -> Any:
    """Mark paid as the dashboard does: each new submission has its own key."""
    body.setdefault("idempotency_key", str(uuid.uuid4()))
    return api.client.post(payments_url(business, booking_id), json=body)


def test_a_new_booking_is_unpaid_with_the_whole_total_due(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    response = api.client.get(payments_url(business, booking_id))

    assert response.status_code == 200
    assert response.json() == {
        "booking_id": booking_id,
        "status": "unpaid",
        "currency": "USD",
        "total": "144.00",
        "paid": "0.00",
        "balance": "144.00",
        # Zelle's 25%, the largest deposit an enabled method asks for.
        "deposit": "36.00",
        "refunded": "0.00",
        "credit": None,
        "payments": [],
        "methods": [
            {
                "key": "zelle",
                "display_name": "Zelle",
                "kind": "manual",
                "enabled": True,
                "instant": True,
            },
            {
                "key": "cash",
                "display_name": "Cash",
                "kind": "manual",
                "enabled": True,
                "instant": False,
            },
            {
                "key": "check",
                "display_name": "Check",
                "kind": "manual",
                "enabled": False,
                "instant": False,
            },
        ],
    }


def test_mark_paid_moves_the_booking_through_every_status(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    deposit = mark(api, business, booking_id, method="zelle", amount="36.00", note="deposit")
    assert deposit.status_code == 201
    assert (deposit.json()["status"], deposit.json()["balance"]) == ("deposit_paid", "108.00")

    rest = mark(api, business, booking_id, method="cash", amount="108")
    assert rest.status_code == 201
    assert (rest.json()["status"], rest.json()["paid"], rest.json()["balance"]) == (
        "paid_in_full",
        "144.00",
        "0.00",
    )

    refund = mark(api, business, booking_id, kind="refund", method="zelle", amount="144.00")
    assert refund.status_code == 201
    summary = refund.json()
    assert (summary["status"], summary["paid"], summary["refunded"]) == (
        "refunded",
        "0.00",
        "144.00",
    )
    assert [(p["kind"], p["method_name"], p["amount"], p["note"]) for p in summary["payments"]] == [
        ("refund", "Zelle", "144.00", None),
        ("payment", "Cash", "108.00", None),
        ("payment", "Zelle", "36.00", "deposit"),
    ]
    # The summary the screen reloads matches what the POST returned.
    assert api.client.get(payments_url(business, booking_id)).json() == summary


def test_a_payment_by_a_method_turned_off_is_still_recorded(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    response = mark(api, business, booking_id, method="check", amount="144.00")

    assert response.status_code == 201
    assert response.json()["status"] == "paid_in_full"
    assert response.json()["payments"][0]["method_name"] == "Check"


@pytest.mark.parametrize(
    ("body", "field", "message"),
    [
        ({"method": "paypal", "amount": "10"}, "method", "'paypal' is not one of"),
        ({"method": "cash", "amount": "0"}, "amount", "greater than 0"),
        ({"method": "cash", "amount": "-5"}, "amount", "greater than 0"),
        ({"method": "cash", "amount": "10.005"}, "amount", "decimal places"),
        ({"method": "cash", "amount": "10", "kind": "chargeback"}, "kind", "payment"),
        (
            {"method": "cash", "amount": "10", "kind": "refund"},
            "amount",
            "cannot be more than the 0.00 paid",
        ),
        ({"method": "cash", "amount": "10", "paid_by": "x"}, "paid_by", "Extra inputs"),
    ],
)
def test_a_bad_payment_is_refused_with_its_field_named(
    api: Api, body: dict[str, Any], field: str, message: str
) -> None:
    business, booking_id = owner_with_booking(api)

    response = mark(api, business, booking_id, **body)

    assert response.status_code == 422
    [problem] = response.json()["detail"]
    assert problem["loc"] == ["body", field]
    assert message in problem["msg"]
    assert api.client.get(payments_url(business, booking_id)).json()["payments"] == []


def test_a_booking_without_a_price_takes_part_payments(api: Api) -> None:
    business = api.business(overrides={"payment_methods": METHODS})
    api.without_routes()
    receipt = book(api, business, airport=None, dropoff="500 Park Ave")
    assert receipt.json()["estimate"] is None
    booking_id = api.requested_id(business, receipt)
    api.log_in_as_owner(business)

    response = mark(api, business, booking_id, method="cash", amount="50")

    assert response.status_code == 201
    summary = response.json()
    assert (summary["status"], summary["total"], summary["balance"]) == (
        "part_paid",
        None,
        None,
    )


@pytest.mark.parametrize("verb", ["get", "post"])
def test_payments_need_the_owner_to_be_logged_in(api: Api, verb: str) -> None:
    business = api.business()
    booking_id = api.requested_id(business, book(api, business))

    url = payments_url(business, booking_id)
    response = (
        api.client.get(url)
        if verb == "get"
        else api.client.post(
            url, json={"method": "cash", "amount": "10", "idempotency_key": str(uuid.uuid4())}
        )
    )

    assert response.status_code == 401


def test_mark_paid_from_another_site_is_refused(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    response = api.client.post(
        payments_url(business, booking_id),
        json={"method": "cash", "amount": "10", "idempotency_key": str(uuid.uuid4())},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403


@pytest.mark.parametrize("verb", ["get", "post"])
def test_another_business_cannot_see_or_mark_a_booking(api: Api, verb: str) -> None:
    other = api.business()
    theirs = api.requested_id(other, book(api, other))
    mine = api.business()
    api.log_in_as_owner(mine)

    for url in (payments_url(mine, theirs), payments_url(other, theirs)):
        response = (
            api.client.get(url)
            if verb == "get"
            else api.client.post(
                url, json={"method": "cash", "amount": "10", "idempotency_key": str(uuid.uuid4())}
            )
        )
        assert response.status_code == 404, url


def test_an_unknown_booking_is_not_found(api: Api) -> None:
    business, _ = owner_with_booking(api)

    response = api.client.get(payments_url(business, uuid.uuid4()))

    assert response.status_code == 404


def test_the_owner_price_is_what_a_phone_booking_owes(api: Api) -> None:
    business = api.business(overrides={"payment_methods": METHODS})
    api.log_in_as_owner(business)
    created = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": FIELDS, "price": "200.00"},
    )
    assert created.status_code == 201, created.text
    booking = created.json()
    assert booking["quote"]["total"] == "144.00"

    response = mark(api, business, booking["id"], method="cash", amount="144.00")

    summary = response.json()
    assert (summary["status"], summary["total"], summary["balance"]) == (
        "deposit_paid",
        "200.00",
        "56.00",
    )


def test_the_inbox_preview_lists_the_payment_lines_approval_sends(api: Api) -> None:
    # The preview and the sent confirmation share S-11's variables, so the
    # payment text in both comes from ridedesk.payments (S-12.AC-2).
    template = {"subject": "Booked", "body": "Ref {booking_number}.\n\n{payment_instructions}"}
    business = api.business(
        overrides={"payment_methods": METHODS, "templates": {"confirmation": template}}
    )
    booking_id = api.requested_id(business, book(api, business))
    api.log_in_as_owner(business)

    [item] = api.client.get(f"/v1/businesses/{business}/inbox").json()

    number = uuid.UUID(booking_id).hex[:8].upper()
    assert item["confirmation"]["body"].splitlines() == [
        f"Ref {number}.",
        "",
        f"Payment reference: {number} (put it in the memo or note)",
        "Zelle: Send it by Zelle. Send to pay@example.com. "
        "Deposit to hold the ride: USD 36.00 (25%).",
        "Cash: Pay the driver.",
    ]
    assert api.client.post(f"/v1/businesses/{business}/bookings/{booking_id}/approve").is_success
    [sent] = api.client.get(f"/v1/businesses/{business}/bookings/{booking_id}/messages").json()
    assert sent["body"] == item["confirmation"]["body"]


def test_a_retried_submission_is_recorded_once(api: Api) -> None:
    business, booking_id = owner_with_booking(api)
    key = str(uuid.uuid4())

    first = mark(api, business, booking_id, method="zelle", amount="36.00", idempotency_key=key)
    # The phone lost the answer and sent the same submission again.
    again = mark(api, business, booking_id, method="zelle", amount="36.00", idempotency_key=key)

    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert len(again.json()["payments"]) == 1
    assert again.json()["paid"] == "36.00"


def test_mark_paid_needs_an_idempotency_key(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    response = api.client.post(
        payments_url(business, booking_id), json={"method": "cash", "amount": "10"}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "idempotency_key"]


def test_only_manual_methods_are_offered_or_accepted(api: Api) -> None:
    card = {
        "key": "card",
        "kind": "automatic",
        "display_name": "Card",
        "instructions": "Pay online.",
        "enabled": True,
    }
    business = api.business(overrides={"payment_methods": [card, *METHODS]})
    booking_id = api.requested_id(business, book(api, business))
    api.log_in_as_owner(business)

    offered = api.client.get(payments_url(business, booking_id)).json()["methods"]
    response = mark(api, business, booking_id, method="card", amount="10")

    assert [m["key"] for m in offered] == ["zelle", "cash", "check"]
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "method"]


def test_a_cancelled_booking_refuses_a_payment_on_kind_but_takes_a_refund(api: Api) -> None:
    business, booking_id = owner_with_booking(api)
    assert mark(api, business, booking_id, method="cash", amount="50").status_code == 201
    with Session(api.engine) as session:
        session.get_one(Booking, uuid.UUID(booking_id)).status = BookingStatus.CANCELLED
        session.commit()

    payment = mark(api, business, booking_id, method="cash", amount="10")
    refund = mark(api, business, booking_id, kind="refund", method="cash", amount="50")

    assert payment.status_code == 422
    assert payment.json()["detail"][0]["loc"] == ["body", "kind"]
    assert refund.status_code == 201
    assert refund.json()["status"] == "refunded"


def test_less_than_the_deposit_is_part_paid(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    response = mark(api, business, booking_id, method="cash", amount="35.99")

    assert (response.json()["status"], response.json()["deposit"]) == ("part_paid", "36.00")


def test_paying_more_than_the_total_shows_a_credit(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    summary = mark(api, business, booking_id, method="cash", amount="150.00").json()

    assert (summary["status"], summary["balance"], summary["credit"]) == (
        "paid_in_full",
        "0.00",
        "6.00",
    )


def test_a_card_payment_can_be_refunded_by_the_owner_but_not_marked_paid(api: Api) -> None:
    card = {
        "key": "card",
        "kind": "automatic",
        "display_name": "Card",
        "instructions": "Pay online.",
        "enabled": True,
    }
    business = api.business(overrides={"payment_methods": [card, *METHODS]})
    booking_id = api.requested_id(business, book(api, business))
    api.log_in_as_owner(business)
    with Session(api.engine) as session:
        session.add(
            Payment(
                business_id=business,
                booking_id=uuid.UUID(booking_id),
                kind=PaymentKind.PAYMENT,
                method="card",
                amount=Decimal("50.00"),
                currency="USD",
                idempotency_key="stripe:checkout:cs_test_owner_refund",
            )
        )
        session.commit()

    refund = mark(api, business, booking_id, method="card", amount="20", kind="refund")
    payment = mark(api, business, booking_id, method="card", amount="20")

    assert refund.status_code == 201
    assert refund.json()["paid"] == "30.00"
    assert payment.status_code == 422
