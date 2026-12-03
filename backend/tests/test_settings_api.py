"""The owner's Settings endpoints: four editable sections, validated, versioned."""

import copy
import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.orm import Session

from ridedesk.config.loader import resolve_config
from ridedesk.models import Business
from tests.api_helpers import Api


def settings_url(business_id: uuid.UUID) -> str:
    return f"/v1/businesses/{business_id}/settings"


def owned_business(api: Api, overrides: dict[str, Any] | None = None) -> uuid.UUID:
    business_id = api.business(overrides=overrides)
    api.log_in_as_owner(business_id)
    return business_id


def load(api: Api, business_id: uuid.UUID) -> dict[str, Any]:
    response = api.client.get(settings_url(business_id))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def as_update(settings: dict[str, Any]) -> dict[str, Any]:
    """What the form sends back: the editable parts of what it loaded (a copy)."""
    settings = copy.deepcopy(settings)
    return {
        "version": settings["version"],
        "pricing": settings["pricing"],
        "hours": settings["hours"],
        "payment_methods": [
            {"key": m["key"], "handle": m["handle"], "enabled": m["enabled"]}
            for m in settings["payment_methods"]
        ],
        "templates": settings["templates"],
    }


def save(api: Api, business_id: uuid.UUID, update: dict[str, Any]) -> Any:
    return api.client.put(settings_url(business_id), json=update)


def error_locs(response: Any) -> list[list[str | int]]:
    assert response.status_code == 422, response.text
    return [error["loc"] for error in response.json()["detail"]]


def sedan_quote(api: Api, business_id: uuid.UUID) -> Decimal:
    response = api.client.post(
        f"/v1/businesses/{business_id}/quotes",
        json={"vehicle_class": "sedan", "pickup_at": "2030-06-03T12:00:00", "hours": 2},
    )
    assert response.status_code == 200, response.text
    return Decimal(response.json()["total"])


# Access


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_settings_need_the_owner_logged_in(api: Api, method: str) -> None:
    business_id = api.business()

    response = api.client.request(method, settings_url(business_id), json={})

    assert response.status_code == 401


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_another_businesss_settings_are_not_found(api: Api, method: str) -> None:
    owned_business(api)
    other = api.business()

    response = api.client.request(method, settings_url(other), json={})

    assert response.status_code == 404


# Reading


def test_settings_show_the_four_editable_sections_at_version_zero(api: Api) -> None:
    settings = load(api, owned_business(api))

    assert set(settings) == {
        "version",
        "vehicle_classes",
        "pricing",
        "hours",
        "payment_methods",
        "templates",
    }
    assert settings["version"] == 0
    assert settings["vehicle_classes"] == [
        {"key": "sedan", "label": "Sedan"},
        {"key": "suv", "label": "SUV"},
    ]
    assert settings["pricing"]["base_fare"] == {"sedan": "50.00", "suv": "80.00"}
    assert settings["hours"] == [{"day": "mon", "open": "08:00:00", "close": "22:00:00"}]
    assert settings["payment_methods"] == [
        {"key": "cash", "display_name": "Cash", "kind": "manual", "handle": None, "enabled": True}
    ]
    assert settings["templates"] == {"confirmation": {"subject": "Booked", "body": "See you soon."}}


# Saving


def test_saving_changes_each_section_and_moves_the_version_on(api: Api) -> None:
    business_id = owned_business(api)
    update = as_update(load(api, business_id))
    update["pricing"]["per_mile"] = "3.75"
    update["hours"] = [
        {"day": "mon", "open": "07:00", "close": "23:00"},
        {"day": "sat", "open": "18:00", "close": "02:00"},
    ]
    update["payment_methods"][0].update(handle="  $TestRides  ", enabled=False)
    update["templates"]["confirmation"]["subject"] = "  You're booked  "

    response = save(api, business_id, update)

    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved == load(api, business_id)
    assert saved["version"] == 1
    assert saved["pricing"]["per_mile"] == "3.75"
    assert [h["day"] for h in saved["hours"]] == ["mon", "sat"]
    # Text from the form is trimmed.
    assert saved["payment_methods"][0]["handle"] == "$TestRides"
    assert saved["payment_methods"][0]["enabled"] is False
    assert saved["templates"]["confirmation"]["subject"] == "You're booked"


def test_an_empty_handle_is_saved_as_no_handle(api: Api) -> None:
    business_id = owned_business(api)
    update = as_update(load(api, business_id))
    update["payment_methods"][0]["handle"] = "   "

    assert save(api, business_id, update).json()["payment_methods"][0]["handle"] is None


def test_a_changed_price_changes_the_next_quote(api: Api) -> None:
    # S-9.AC-3. Two hours at the sedan's hourly rate (75.00), plus 20% gratuity.
    business_id = owned_business(api)
    assert sedan_quote(api, business_id) == Decimal("180.00")
    update = as_update(load(api, business_id))
    update["pricing"]["hourly"]["rate"]["sedan"] = "100.00"

    assert save(api, business_id, update).status_code == 200

    assert sedan_quote(api, business_id) == Decimal("240.00")


def test_overrides_outside_the_settings_sections_are_kept(api: Api) -> None:
    business_id = owned_business(api, overrides={"flags": {"large_group_passengers": 4}})
    update = as_update(load(api, business_id))
    update["pricing"]["per_mile"] = "3.75"
    assert save(api, business_id, update).status_code == 200

    response = api.client.post(
        f"/v1/businesses/{business_id}/bookings",
        json={
            "fields": {
                "name": "Ada",
                "email": "ada@example.com",
                "pickup": "1 Main St",
                "pickup_at": "2030-06-03T12:00:00",
                "passengers": 5,
                "vehicle_class": "suv",
                "hours": 2,
            }
        },
    )

    assert "large_group" in [flag["key"] for flag in response.json()["flags"]]


# Rejected saves keep the old config (S-9.AC-2)


def test_an_invalid_value_is_rejected_at_its_field_and_the_old_config_stays(api: Api) -> None:
    business_id = owned_business(api)
    before = load(api, business_id)
    update = as_update(before)
    update["pricing"]["gratuity_percent"] = "150"
    update["pricing"]["per_mile"] = "4.00"  # a valid edit in the same save

    response = save(api, business_id, update)

    assert error_locs(response) == [["body", "pricing", "gratuity_percent"]]
    assert "less than or equal to 100" in response.json()["detail"][0]["msg"]
    assert load(api, business_id) == before
    assert sedan_quote(api, business_id) == Decimal("180.00")


@pytest.mark.parametrize(
    ("change", "loc", "message"),
    [
        # Rules that span sections, checked on the merged config.
        (
            lambda u: u["pricing"]["base_fare"].update(van="90.00"),
            ["body", "pricing", "base_fare", "van"],
            "unknown vehicle class 'van'",
        ),
        (
            lambda u: u["hours"].append({"day": "mon", "open": "09:00", "close": "17:00"}),
            ["body", "hours", 1, "day"],
            "duplicate day 'mon'",
        ),
        # Rules for what Settings may change.
        (
            lambda u: u["pricing"].update(currency="EUR"),
            ["body", "pricing", "currency"],
            "cannot be changed",
        ),
        (
            lambda u: u["payment_methods"].append({"key": "bitcoin", "enabled": True}),
            ["body", "payment_methods", 1, "key"],
            "unknown payment method 'bitcoin'",
        ),
        (
            lambda u: u["payment_methods"].append({"key": "cash", "enabled": False}),
            ["body", "payment_methods", 1, "key"],
            "listed twice",
        ),
        (
            lambda u: u["templates"].update(invoice={"subject": "Pay", "body": "Now"}),
            ["body", "templates", "invoice"],
            "unknown message template 'invoice'",
        ),
        # S-11's template check runs on every save: a typo is caught at its field.
        (
            lambda u: u["templates"]["confirmation"].update(subject="Hi {customer}"),
            ["body", "templates", "confirmation", "subject"],
            "unknown variable 'customer'",
        ),
        # A method cannot be removed, since payment records refer to its key.
        (
            lambda u: u.update(payment_methods=[]),
            ["body", "payment_methods"],
            "missing payment method 'cash'",
        ),
    ],
)
def test_a_rule_breaking_save_names_the_field_and_stores_nothing(
    api: Api, change: Any, loc: list[str | int], message: str
) -> None:
    business_id = owned_business(api)
    before = load(api, business_id)
    update = as_update(before)
    change(update)

    response = save(api, business_id, update)

    assert error_locs(response) == [loc]
    assert message in response.json()["detail"][0]["msg"]
    assert load(api, business_id) == before


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        # S-9.AC-1: nothing outside the four sections can be changed.
        (lambda u: u.update(flags={"large_group_passengers": 2}), ["body", "flags"]),
        (
            lambda u: u["payment_methods"][0].update(display_name="Free"),
            ["body", "payment_methods", 0, "display_name"],
        ),
        (
            lambda u: u["templates"]["confirmation"].update(subject=" "),
            ["body", "templates", "confirmation", "subject"],
        ),
        (
            lambda u: u["payment_methods"][0].update(handle="x" * 101),
            ["body", "payment_methods", 0, "handle"],
        ),
        # A line break in a subject could add an email header.
        (
            lambda u: u["templates"]["confirmation"].update(subject="Hi\r\nBcc: x@example.com"),
            ["body", "templates", "confirmation", "subject"],
        ),
    ],
)
def test_fields_outside_the_settings_or_out_of_bounds_are_rejected(
    api: Api, change: Any, loc: list[str | int]
) -> None:
    business_id = owned_business(api)
    before = load(api, business_id)
    update = as_update(before)
    change(update)

    assert error_locs(save(api, business_id, update)) == [loc]
    assert load(api, business_id) == before


@pytest.mark.parametrize("amount", ["1E+12", "10000000"])
def test_a_price_too_large_or_in_exponent_form_is_rejected_at_its_field(
    api: Api, amount: str
) -> None:
    business_id = owned_business(api)
    before = load(api, business_id)
    update = as_update(before)
    update["pricing"]["base_fare"]["sedan"] = amount

    response = save(api, business_id, update)

    assert error_locs(response) == [["body", "pricing", "base_fare", "sedan"]]
    assert load(api, business_id) == before


# Two tabs


def test_a_save_from_a_stale_version_is_refused_with_a_conflict(api: Api) -> None:
    business_id = owned_business(api)
    first_tab = as_update(load(api, business_id))
    second_tab = as_update(load(api, business_id))
    first_tab["pricing"]["per_mile"] = "3.75"
    second_tab["pricing"]["per_mile"] = "9.99"
    assert save(api, business_id, first_tab).status_code == 200

    response = save(api, business_id, second_tab)

    assert response.status_code == 409
    after = load(api, business_id)
    assert (after["pricing"]["per_mile"], after["version"]) == ("3.75", 1)


def test_a_payment_method_cannot_be_renamed(api: Api) -> None:
    business_id = owned_business(api)
    before = load(api, business_id)
    update = as_update(before)
    update["payment_methods"][0]["key"] = "cash_on_pickup"

    response = save(api, business_id, update)

    assert sorted(map(str, error_locs(response))) == sorted(
        map(str, [["body", "payment_methods", 0, "key"], ["body", "payment_methods"]])
    )
    assert load(api, business_id) == before


def test_a_saved_payment_method_keeps_everything_but_its_handle_and_switch(api: Api) -> None:
    business_id = owned_business(api)
    update = as_update(load(api, business_id))
    update["payment_methods"][0].update(handle="$TestRides", enabled=False)
    assert save(api, business_id, update).status_code == 200

    with Session(api.engine) as session:
        business = session.get_one(Business, business_id)
        config = resolve_config(session, business, api.verticals_dir)

    [method] = config.payment_methods
    assert (method.key, method.kind, method.display_name, method.instructions) == (
        "cash",
        "manual",
        "Cash",
        "Pay the driver.",
    )
    assert (method.handle, method.enabled) == ("$TestRides", False)


def test_a_stale_save_is_a_conflict_even_when_its_values_are_invalid(api: Api) -> None:
    # The version is compared first, so a stale tab is told to reload rather
    # than to fix values that may already have changed.
    business_id = owned_business(api)
    first_tab = as_update(load(api, business_id))
    second_tab = as_update(load(api, business_id))
    assert save(api, business_id, first_tab).status_code == 200
    second_tab["pricing"]["base_fare"]["van"] = "90.00"

    assert save(api, business_id, second_tab).status_code == 409
