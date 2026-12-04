"""The booking widget calls the public API from the business's own website."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from ridedesk.config.loader import resolve_config
from ridedesk.main import create_app
from ridedesk.settings import Settings
from tests.api_helpers import Api, local_noon
from tests.factories import suite_settings
from tests.test_suggestions import DRAFT, UNUSUAL, llm

SITE = "https://example-car-service.example.com"
OTHER_SITE = "https://someone-else.example"
DEV_PAGE = "http://localhost:4300"


def business_for(api: Api, *origins: str) -> uuid.UUID:
    return api.business(overrides={"widget": {"allowed_origins": list(origins)}})


def preflight(client: TestClient, path: str, origin: str, method: str = "POST") -> Response:
    response: Response = client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "content-type",
        },
    )
    return response


def quote_body() -> dict[str, str]:
    return {
        "vehicle_class": "sedan",
        "pickup": "1 Main St",
        "dropoff": "500 Park Ave",
        "pickup_at": local_noon(),
    }


def test_the_business_site_may_read_its_public_config(api: Api) -> None:
    business = business_for(api, SITE)

    response = api.client.get(f"/v1/businesses/{business}/public-config", headers={"Origin": SITE})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == SITE
    assert "Origin" in response.headers["vary"]
    # The widget sends no cookies, so the owner's session never rides along.
    assert "access-control-allow-credentials" not in response.headers


def test_another_site_gets_no_cors_headers(api: Api) -> None:
    business = business_for(api, SITE)

    response = api.client.get(
        f"/v1/businesses/{business}/public-config", headers={"Origin": OTHER_SITE}
    )

    assert "access-control-allow-origin" not in response.headers
    assert "Origin" in response.headers["vary"]


def test_one_business_allowing_a_site_does_not_open_another(api: Api) -> None:
    business_for(api, SITE)
    other = business_for(api)

    response = api.client.get(f"/v1/businesses/{other}/public-config", headers={"Origin": SITE})

    assert "access-control-allow-origin" not in response.headers


def test_a_preflight_for_a_quote_is_answered(api: Api) -> None:
    business = business_for(api, SITE)

    response = preflight(api.client, f"/v1/businesses/{business}/quotes", SITE)

    assert response.status_code == 204
    headers = response.headers
    assert headers["access-control-allow-origin"] == SITE
    assert headers["access-control-allow-methods"] == "POST"
    assert headers["access-control-allow-headers"].lower() == "content-type"
    assert "access-control-allow-credentials" not in headers


def test_a_quote_and_a_booking_from_the_site_are_readable(api: Api) -> None:
    business = business_for(api, SITE)

    quote = api.client.post(
        f"/v1/businesses/{business}/quotes", json=quote_body(), headers={"Origin": SITE}
    )
    booking = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={
            "fields": {"name": "Ada", "email": "ada@example.com", **quote_body(), "passengers": 2}
        },
        headers={"Origin": SITE},
    )

    assert quote.status_code == 200
    assert quote.headers["access-control-allow-origin"] == SITE
    assert booking.status_code == 201, booking.text
    assert booking.headers["access-control-allow-origin"] == SITE


def test_a_preflight_from_another_site_is_refused(api: Api) -> None:
    business = business_for(api, SITE)

    response = preflight(api.client, f"/v1/businesses/{business}/bookings", OTHER_SITE)

    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


def test_a_preflight_for_a_method_the_route_does_not_take_is_refused(api: Api) -> None:
    business = business_for(api, SITE)

    response = preflight(api.client, f"/v1/businesses/{business}/bookings", SITE, "DELETE")

    assert response.status_code == 403


def test_owner_routes_never_get_cors_headers(api: Api) -> None:
    business = business_for(api, SITE)
    api.log_in_as_owner(business)

    listing = api.client.get(f"/v1/businesses/{business}/bookings", headers={"Origin": SITE})
    me = api.client.get("/v1/auth/me", headers={"Origin": SITE})
    login = preflight(api.client, "/v1/auth/login", SITE)

    assert "access-control-allow-origin" not in listing.headers
    assert "access-control-allow-origin" not in me.headers
    assert "access-control-allow-origin" not in login.headers


def test_no_dev_origins_are_allowed_unless_configured() -> None:
    assert Settings.model_fields["cors_dev_origins"].default == []


def test_configured_dev_origins_are_allowed_for_every_business(api: Api) -> None:
    # The suite sets the local test pages, as .env.example does.
    business = business_for(api)

    response = api.client.get(
        f"/v1/businesses/{business}/public-config", headers={"Origin": DEV_PAGE}
    )

    assert response.headers["access-control-allow-origin"] == DEV_PAGE


def test_the_dev_default_can_be_turned_off(database_url: str, api: Api) -> None:
    business = business_for(api)
    settings = suite_settings(
        database_url=database_url, verticals_dir=api.verticals_dir, cors_dev_origins=[]
    )

    with TestClient(create_app(settings), base_url="https://testserver") as client:
        response = client.get(
            f"/v1/businesses/{business}/public-config", headers={"Origin": DEV_PAGE}
        )

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_an_unknown_or_malformed_business_gets_no_cors_headers(api: Api) -> None:
    unknown = api.client.get(
        f"/v1/businesses/{uuid.uuid4()}/public-config", headers={"Origin": SITE}
    )
    malformed = api.client.get("/v1/businesses/not-an-id/public-config", headers={"Origin": SITE})

    assert unknown.status_code == 404
    assert "access-control-allow-origin" not in unknown.headers
    assert malformed.status_code == 422
    assert "access-control-allow-origin" not in malformed.headers


def booking_fields() -> dict[str, object]:
    return {"name": "Ada", "email": "ada@example.com", **quote_body(), "passengers": 9}


def test_an_allowed_site_can_book_while_owner_routes_refuse_it(api: Api) -> None:
    # S-5's Origin check guards owner writes only; online requests come from
    # the business's website by design.
    business = business_for(api, SITE)
    api.log_in_as_owner(business)

    booking = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"fields": booking_fields()},
        headers={"Origin": SITE},
    )
    phone = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"source": "phone", "fields": booking_fields()},
        headers={"Origin": SITE},
    )

    assert booking.status_code == 201, booking.text
    assert booking.headers["access-control-allow-origin"] == SITE
    # Cross-site, so a receipt even with the owner's cookie in the browser.
    assert set(booking.json()) == {"booking_number", "status", "estimate"}
    # The owner's own write from that site is still refused, cookie or not.
    assert phone.status_code == 403
    assert phone.json()["detail"] == "Cross-site request refused"


def test_a_customer_gets_a_receipt_without_internal_details(api: Api) -> None:
    business = business_for(api, SITE)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"fields": booking_fields()},
        headers={"Origin": SITE},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"booking_number", "status", "estimate"}
    assert body["status"] == "requested"
    [saved] = api.bookings(business)
    assert body["booking_number"] == saved.id.hex[:8].upper()
    assert body["estimate"] == {"currency": "USD", "total": str(saved.quote_total)}
    # The booking was flagged (9 passengers is a large group), but the customer
    # never sees flags, their reasons or the owner's fields.
    assert saved.flags
    text = response.text
    for internal in ("flags", "large_group", saved.flags[0]["reason"], "driver", "fields"):
        assert internal not in text


def test_a_request_that_cannot_be_priced_has_no_estimate(api: Api) -> None:
    business = business_for(api)
    fields = booking_fields()
    del fields["dropoff"]

    response = api.client.post(f"/v1/businesses/{business}/bookings", json={"fields": fields})

    assert response.status_code == 201, response.text
    assert response.json()["estimate"] is None


def test_the_owner_still_gets_the_full_booking_back(api: Api) -> None:
    business = business_for(api)
    api.log_in_as_owner(business)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings", json={"fields": booking_fields()}
    )

    assert response.status_code == 201
    assert response.json()["flags"]


def test_an_unusual_request_from_the_site_gets_a_receipt_and_still_its_draft(api: Api) -> None:
    business = api.business(overrides={**UNUSUAL, "widget": {"allowed_origins": [SITE]}})
    llm(api).queue(DRAFT)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"fields": booking_fields()},
        headers={"Origin": SITE},
    )

    assert response.status_code == 201, response.text
    assert set(response.json()) == {"booking_number", "status", "estimate"}
    assert "suggestion" not in response.text
    [saved] = api.bookings(business)
    assert saved.ai_suggestion is not None
    assert saved.ai_suggestion["status"] == "ready"


def test_the_owner_of_another_business_gets_a_receipt(api: Api) -> None:
    business, mine = business_for(api), business_for(api)
    api.log_in_as_owner(mine)

    response = api.client.post(
        f"/v1/businesses/{business}/bookings", json={"fields": booking_fields()}
    )

    assert response.status_code == 201
    assert set(response.json()) == {"booking_number", "status", "estimate"}


def test_the_owner_gets_a_receipt_when_the_request_is_cross_site(api: Api) -> None:
    # Same rule as the owner routes' Origin check: his cookie alone is not enough.
    business = business_for(api)
    api.log_in_as_owner(business)

    same_site = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"fields": booking_fields()},
        headers={"Origin": "https://testserver"},
    )
    cross_site = api.client.post(
        f"/v1/businesses/{business}/bookings",
        json={"fields": booking_fields()},
        headers={"Origin": OTHER_SITE},
    )

    assert "flags" in same_site.json()
    assert set(cross_site.json()) == {"booking_number", "status", "estimate"}


def test_vary_origin_is_sent_even_without_an_origin(api: Api) -> None:
    # A shared cache must not serve a response without CORS headers to the site.
    business = business_for(api, SITE)

    response = api.client.get(f"/v1/businesses/{business}/public-config")

    assert response.status_code == 200
    assert "Origin" in response.headers["vary"]
    assert "access-control-allow-origin" not in response.headers


def test_a_preflight_answer_varies_by_origin(api: Api) -> None:
    business = business_for(api, SITE)

    allowed = preflight(api.client, f"/v1/businesses/{business}/quotes", SITE)
    refused = preflight(api.client, f"/v1/businesses/{business}/quotes", OTHER_SITE)

    assert allowed.status_code == 204
    assert "Origin" in allowed.headers["vary"]
    assert "Origin" in refused.headers["vary"]


def test_an_options_request_that_is_not_a_preflight_passes_through(api: Api) -> None:
    business = business_for(api, SITE)

    response = api.client.options(f"/v1/businesses/{business}/quotes", headers={"Origin": SITE})

    # Not a preflight, so the app answers it: the route takes POST only.
    assert response.status_code == 405
    assert "access-control-allow-origin" not in response.headers
    assert "Origin" in response.headers["vary"]


def test_allowed_origins_are_cached_briefly(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    business = business_for(api, SITE)
    calls: list[object] = []
    real = resolve_config

    def counting(*args: Any) -> Any:
        calls.append(args)
        return real(*args)

    monkeypatch.setattr("ridedesk.api.public_routes.resolve_config", counting)
    for _ in range(3):
        response = api.client.get(
            f"/v1/businesses/{business}/public-config", headers={"Origin": SITE}
        )
        assert response.headers["access-control-allow-origin"] == SITE

    assert len(calls) == 1
