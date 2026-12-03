"""The owner's payment summary and one-tap mark paid (S-12.AC-3)."""

import uuid
from typing import Any

import pytest

from tests.api_helpers import Api
from tests.test_bookings_api import book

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
    booking = book(api, business).json()
    assert booking["quote"]["total"] == "144.00"
    api.log_in_as_owner(business)
    return business, booking["id"]


def mark(api: Api, business: uuid.UUID, booking_id: str, **body: Any) -> Any:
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
    assert (summary["status"], summary["paid"]) == ("refunded", "0.00")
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
    booking = book(api, business, airport=None, dropoff="500 Park Ave").json()
    assert booking["quote"] is None
    api.log_in_as_owner(business)

    response = mark(api, business, booking["id"], method="cash", amount="50")

    assert response.status_code == 201
    summary = response.json()
    assert (summary["status"], summary["total"], summary["balance"]) == (
        "deposit_paid",
        None,
        None,
    )


@pytest.mark.parametrize("verb", ["get", "post"])
def test_payments_need_the_owner_to_be_logged_in(api: Api, verb: str) -> None:
    business = api.business()
    booking = book(api, business).json()

    url = payments_url(business, booking["id"])
    response = (
        api.client.get(url)
        if verb == "get"
        else api.client.post(url, json={"method": "cash", "amount": "10"})
    )

    assert response.status_code == 401


def test_mark_paid_from_another_site_is_refused(api: Api) -> None:
    business, booking_id = owner_with_booking(api)

    response = api.client.post(
        payments_url(business, booking_id),
        json={"method": "cash", "amount": "10"},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403


@pytest.mark.parametrize("verb", ["get", "post"])
def test_another_business_cannot_see_or_mark_a_booking(api: Api, verb: str) -> None:
    other = api.business()
    theirs = book(api, other).json()["id"]
    mine = api.business()
    api.log_in_as_owner(mine)

    for url in (payments_url(mine, theirs), payments_url(other, theirs)):
        response = (
            api.client.get(url)
            if verb == "get"
            else api.client.post(url, json={"method": "cash", "amount": "10"})
        )
        assert response.status_code == 404, url


def test_an_unknown_booking_is_not_found(api: Api) -> None:
    business, _ = owner_with_booking(api)

    response = api.client.get(payments_url(business, uuid.uuid4()))

    assert response.status_code == 404
