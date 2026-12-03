"""The booking widget calls the public API from the business's own website."""

import uuid

from fastapi.testclient import TestClient
from httpx import Response

from ridedesk.main import create_app
from ridedesk.settings import Settings
from tests.api_helpers import Api, local_noon

SITE = "https://justified.example"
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


def test_the_local_test_pages_are_allowed_by_default(api: Api) -> None:
    business = business_for(api)

    response = api.client.get(
        f"/v1/businesses/{business}/public-config", headers={"Origin": DEV_PAGE}
    )

    assert response.headers["access-control-allow-origin"] == DEV_PAGE


def test_the_dev_default_can_be_turned_off(database_url: str, api: Api) -> None:
    business = business_for(api)
    settings = Settings(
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
