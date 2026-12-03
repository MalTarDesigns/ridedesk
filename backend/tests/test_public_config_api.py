import json
import uuid

import yaml

from tests.api_helpers import Api
from tests.conftest import BACKEND_DIR


def public_config(api: Api, business_id: uuid.UUID | str) -> dict[str, object]:
    response = api.client.get(f"/v1/businesses/{business_id}/public-config")
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def test_the_widget_gets_the_name_branding_and_form(api: Api) -> None:
    business = api.business(
        overrides={
            "profile": {
                "name": "Justified Transport",
                "branding": {
                    "logo_url": "https://example.com/logo.png",
                    "primary_color": "#0a2342",
                    "accent_color": "#c9a227",
                    "font_family": "Georgia, serif",
                },
            }
        }
    )

    body = public_config(api, business)

    assert body["name"] == "Justified Transport"
    assert body["branding"] == {
        "logo_url": "https://example.com/logo.png",
        "primary_color": "#0a2342",
        "accent_color": "#c9a227",
        "font_family": "Georgia, serif",
    }
    fields = body["form_fields"]
    assert isinstance(fields, list)
    assert [field["key"] for field in fields] == [
        "name",
        "email",
        "pickup",
        "dropoff",
        "pickup_at",
        "passengers",
        "vehicle_class",
        "hours",
        "airport",
        "notes",
    ]
    assert fields[4] == {
        "key": "pickup_at",
        "label": "When",
        "type": "datetime",
        "required": True,
        "options": [],
    }


def test_select_options_carry_the_labels_the_customer_reads(api: Api) -> None:
    fields = public_config(api, api.business())["form_fields"]
    assert isinstance(fields, list)
    by_key = {field["key"]: field for field in fields}

    # Vehicle classes show their labels; other options are their own label.
    assert by_key["vehicle_class"]["options"] == [
        {"value": "sedan", "label": "Sedan"},
        {"value": "suv", "label": "SUV"},
    ]
    assert by_key["airport"]["options"] == [{"value": "JFK", "label": "JFK"}]


def test_trip_type_options_use_the_trip_type_labels(api: Api) -> None:
    fields = public_config(api, api.business("car_service"))["form_fields"]
    assert isinstance(fields, list)
    trip_type = next(field for field in fields if field["key"] == "trip_type")

    assert trip_type["options"][0] == {"value": "airport", "label": "Airport transfer"}


def test_quote_fields_are_the_form_keys_that_feed_the_quote(api: Api) -> None:
    body = public_config(api, api.business())

    assert body["quote_fields"] == [
        "pickup",
        "dropoff",
        "pickup_at",
        "passengers",
        "vehicle_class",
        "hours",
        "airport",
    ]


def test_nothing_but_the_widget_fields_leaks(api: Api) -> None:
    business = api.business(
        "car_service", overrides={"widget": {"allowed_origins": ["https://secret-site.example"]}}
    )

    body = public_config(api, business)

    assert set(body) == {"name", "branding", "form_fields", "quote_fields"}
    # No value from any private section of the real config appears anywhere.
    text = json.dumps(body)
    private = yaml.safe_load((BACKEND_DIR / "verticals" / "car_service.yaml").read_text())
    leaks = [
        "per_mile",
        "base_fare",
        "3.50",
        "65.00",
        private["profile"]["contact"]["email"],
        private["profile"]["contact"]["phone"],
        "https://secret-site.example",
        *(method["key"] for method in private["payment_methods"]),
        *(method["handle"] for method in private["payment_methods"] if method.get("handle")),
        *(template["subject"] for template in private["templates"].values()),
        private["agent"]["tone"],
    ]
    assert [leak for leak in leaks if leak in text] == []


def test_an_unknown_business_is_404(api: Api) -> None:
    response = api.client.get(f"/v1/businesses/{uuid.uuid4()}/public-config")

    assert response.status_code == 404


def test_it_needs_no_login(api: Api) -> None:
    business = api.business()
    api.client.cookies.clear()

    assert api.client.get(f"/v1/businesses/{business}/public-config").status_code == 200
