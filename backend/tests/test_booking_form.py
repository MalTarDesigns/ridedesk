from typing import Any

import pytest

from ridedesk.booking_form import FormError, validate_fields
from ridedesk.config.schema import FormField

FORM = [
    FormField(key="name", label="Name", type="text", required=True),
    FormField(key="email", label="Email", type="email", required=True),
    FormField(key="phone", label="Phone", type="phone"),
    FormField(key="pickup_at", label="When", type="datetime", required=True),
    FormField(key="passengers", label="Passengers", type="number"),
    FormField(key="vehicle_class", label="Vehicle", type="select", options=["sedan", "suv"]),
    FormField(key="notes", label="Notes", type="textarea"),
]

VALID: dict[str, Any] = {
    "name": "  Ada Lovelace ",
    "email": "ada@example.com",
    "pickup_at": "2027-01-04T18:30:00",
    "passengers": 3,
    "vehicle_class": "suv",
}


def problems(submitted: dict[str, Any]) -> dict[str, str]:
    with pytest.raises(FormError) as raised:
        validate_fields(FORM, submitted)
    return dict(raised.value.problems)


def test_valid_fields_come_back_cleaned() -> None:
    assert validate_fields(FORM, {**VALID, "notes": "", "phone": None}) == {
        "name": "Ada Lovelace",
        "email": "ada@example.com",
        "pickup_at": "2027-01-04T18:30:00",
        "passengers": 3,
        "vehicle_class": "suv",
    }


def test_required_fields_must_be_present_and_not_blank() -> None:
    assert problems({**VALID, "name": "   ", "email": None} | {"pickup_at": ""}) == {
        "name": "this field is required",
        "email": "this field is required",
        "pickup_at": "this field is required",
    }
    assert "name" in problems({k: v for k, v in VALID.items() if k != "name"})


def test_unknown_fields_are_rejected() -> None:
    assert problems({**VALID, "price": 1}) == {"price": "not a field on this form"}


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("email", "not-an-email", "enter a valid email address"),
        ("pickup_at", "next tuesday", "enter a date and time like 2027-01-04T18:30"),
        ("passengers", "three", "enter a number"),
        ("passengers", True, "enter a number"),
        ("passengers", -1, "enter a number of 0 or more"),
        ("vehicle_class", "limo", "choose one of: sedan, suv"),
        ("name", 42, "enter text"),
        ("notes", "x" * 2001, "keep this under 2000 characters"),
    ],
)
def test_each_type_is_checked(key: str, value: Any, message: str) -> None:
    assert problems({**VALID, key: value}) == {key: message}


def test_every_problem_is_reported_at_once() -> None:
    assert set(problems({"email": "nope", "extra": 1})) == {
        "name",
        "email",
        "pickup_at",
        "extra",
    }


def test_an_email_longer_than_an_address_can_be_is_rejected() -> None:
    # RFC 5321 caps a forward path at 256 octets, so a usable address is at most 254.
    longest = "a" * 64 + "@" + "b" * 185 + ".com"
    assert len(longest) == 254

    validate_fields(FORM, {**VALID, "email": longest})
    assert problems({**VALID, "email": "a" + longest}) == {
        "email": "keep an email address to 254 characters"
    }
