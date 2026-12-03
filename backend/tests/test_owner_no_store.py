"""Owner responses are never stored by a browser cache or a CDN in front of the API."""

import uuid

from sqlalchemy.orm import Session

from tests.api_helpers import Api
from tests.test_reports import seed_week

NO_STORE = "private, no-store"


def seeded_owner(api: Api) -> uuid.UUID:
    with Session(api.engine) as session:
        business_id = seed_week(session).id
    api.log_in_as_owner(business_id)
    return business_id


def test_the_report_and_its_pdf_are_not_stored(api: Api) -> None:
    business_id = seeded_owner(api)
    url = f"/v1/businesses/{business_id}/reports/weekly"

    for path in (url, f"{url}/pdf"):
        response = api.client.get(path, params={"week": "2026-W49"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == NO_STORE


def test_every_owner_route_is_not_stored_even_when_refused(api: Api) -> None:
    business_id = seeded_owner(api)
    other = uuid.uuid4()

    assert api.client.get("/v1/auth/me").headers["cache-control"] == NO_STORE
    assert (
        api.client.get(f"/v1/businesses/{business_id}/drivers").headers["cache-control"] == NO_STORE
    )
    refused = api.client.get(f"/v1/businesses/{other}/reports/weekly")
    assert refused.status_code == 404
    assert refused.headers["cache-control"] == NO_STORE


def test_a_public_route_is_left_alone(api: Api) -> None:
    with Session(api.engine) as session:
        business_id = seed_week(session).id

    response = api.client.get(f"/v1/businesses/{business_id}/public-config")

    assert response.status_code == 200
    assert "cache-control" not in response.headers
