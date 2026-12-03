import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ridedesk.auth import SESSION_COOKIE, create_owner, hash_token
from ridedesk.main import create_app
from ridedesk.models import Business, Owner, OwnerSession
from tests.factories import suite_settings

PASSWORD = "a long test password"  # noqa: S105  (a test fixture, not a secret)


@pytest.fixture
def db(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def owner(db: Session) -> Owner:
    business = Business(
        slug=f"test-{uuid.uuid4().hex[:8]}",
        name="Test Rides",
        timezone="America/New_York",
        vertical="car_service",
    )
    db.add(business)
    db.flush()
    owner = create_owner(db, business, f"owner-{uuid.uuid4().hex[:8]}@example.com", PASSWORD)
    db.commit()
    return owner


def login(client: TestClient, email: str, password: str = PASSWORD) -> int:
    response = client.post("/v1/auth/login", json={"email": email, "password": password})
    return int(response.status_code)


def test_login_sets_an_http_only_session_cookie_and_me_returns_the_owner(
    client: TestClient, owner: Owner
) -> None:
    response = client.post("/v1/auth/login", json={"email": owner.email, "password": PASSWORD})

    assert response.status_code == 204
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Secure" in cookie

    me = client.get("/v1/auth/me")
    assert me.status_code == 200
    assert me.json() == {
        "email": owner.email,
        "business_id": str(owner.business_id),
        "business_name": "Test Rides",
        "timezone": "America/New_York",
    }


def test_login_ignores_email_case(client: TestClient, owner: Owner) -> None:
    assert login(client, owner.email.upper()) == 204


@pytest.mark.parametrize("case", ["wrong password", "unknown email"])
def test_a_failed_login_gives_one_message_whatever_was_wrong(
    client: TestClient, owner: Owner, case: str
) -> None:
    email = owner.email if case == "wrong password" else "nobody@example.com"
    password = "not the password" if case == "wrong password" else PASSWORD

    response = client.post("/v1/auth/login", json={"email": email, "password": password})

    assert response.status_code == 401
    assert response.json() == {"detail": "Email or password is incorrect"}
    assert SESSION_COOKIE not in response.cookies


def test_the_session_token_is_stored_only_as_a_hash(
    client: TestClient, owner: Owner, db: Session
) -> None:
    login(client, owner.email)
    token = client.cookies[SESSION_COOKIE]

    stored = db.scalars(select(OwnerSession).where(OwnerSession.owner_id == owner.id)).one()
    assert stored.token_hash == hash_token(token)
    assert stored.business_id == owner.business_id


def test_me_rejects_a_request_without_a_session(client: TestClient) -> None:
    response = client.get("/v1/auth/me")

    assert response.status_code == 401
    assert response.json() == {"detail": "Not logged in"}


def test_me_rejects_an_unknown_token(client: TestClient) -> None:
    client.cookies.set(SESSION_COOKIE, "made-up-token")

    assert client.get("/v1/auth/me").status_code == 401


def test_me_rejects_an_expired_session(client: TestClient, owner: Owner, db: Session) -> None:
    login(client, owner.email)
    stored = db.scalars(select(OwnerSession).where(OwnerSession.owner_id == owner.id)).one()
    stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()

    assert client.get("/v1/auth/me").status_code == 401


def test_logout_ends_the_session_on_the_server(
    client: TestClient, owner: Owner, db: Session
) -> None:
    login(client, owner.email)
    token = client.cookies[SESSION_COOKIE]

    response = client.post("/v1/auth/logout")

    assert response.status_code == 204
    # Replaying the old token must fail too, not only the cleared cookie.
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/v1/auth/me").status_code == 401
    assert db.scalars(select(OwnerSession).where(OwnerSession.owner_id == owner.id)).all() == []


def test_logout_without_a_session_still_succeeds(client: TestClient) -> None:
    assert client.post("/v1/auth/logout").status_code == 204


def test_login_rejects_unknown_body_fields(client: TestClient) -> None:
    response = client.post(
        "/v1/auth/login", json={"email": "a@example.com", "password": "x", "admin": True}
    )

    assert response.status_code == 422


def test_login_ends_the_session_the_browser_already_holds(
    client: TestClient, owner: Owner, db: Session
) -> None:
    login(client, owner.email)
    old_token = client.cookies[SESSION_COOKIE]

    assert login(client, owner.email) == 204

    # One live session, and the replaced token no longer works.
    assert len(db.scalars(select(OwnerSession).where(OwnerSession.owner_id == owner.id)).all()) == 1
    new_token = client.cookies[SESSION_COOKIE]
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, old_token)
    assert client.get("/v1/auth/me").status_code == 401
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, new_token)
    assert client.get("/v1/auth/me").status_code == 200


def test_repeated_failures_for_an_email_are_throttled(client: TestClient, owner: Owner) -> None:
    for _ in range(10):
        assert login(client, owner.email, "not the password") == 401

    response = client.post("/v1/auth/login", json={"email": owner.email, "password": PASSWORD})

    # Even the right password waits, so guessing cannot continue at full speed.
    assert response.status_code == 429
    assert 0 < int(response.headers["Retry-After"]) <= 15 * 60
    assert SESSION_COOKIE not in response.cookies


def test_failures_from_one_address_are_throttled_across_emails(
    client: TestClient, owner: Owner
) -> None:
    for i in range(10):
        assert login(client, f"nobody-{i}@example.com", "not the password") == 401

    assert login(client, owner.email) == 429


def test_a_successful_login_resets_the_count(client: TestClient, owner: Owner) -> None:
    for _ in range(9):
        login(client, owner.email, "not the password")
    assert login(client, owner.email) == 204
    for _ in range(9):
        login(client, owner.email, "not the password")

    assert login(client, owner.email) == 204


def test_login_needs_a_json_body(client: TestClient, owner: Owner) -> None:
    body = json.dumps({"email": owner.email, "password": PASSWORD})

    no_type = client.post("/v1/auth/login", content=body)
    as_text = client.post("/v1/auth/login", content=body, headers={"Content-Type": "text/plain"})

    assert no_type.status_code == 422
    assert as_text.status_code == 422
    assert SESSION_COOKIE not in client.cookies


def test_login_from_another_site_is_refused(client: TestClient, owner: Owner) -> None:
    response = client.post(
        "/v1/auth/login",
        json={"email": owner.email, "password": PASSWORD},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert SESSION_COOKIE not in client.cookies


def test_login_from_its_own_origin_is_accepted(client: TestClient, owner: Owner) -> None:
    response = client.post(
        "/v1/auth/login",
        json={"email": owner.email, "password": PASSWORD},
        headers={"Origin": "https://testserver"},
    )

    assert response.status_code == 204


def test_logout_from_another_site_is_refused(client: TestClient, owner: Owner) -> None:
    login(client, owner.email)

    response = client.post("/v1/auth/logout", headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert client.get("/v1/auth/me").status_code == 200


def proxied_client(database_url: str, **overrides: object) -> TestClient:
    """The app as Cloud Run runs it: one trusted proxy hop in front, unless overridden."""
    settings = suite_settings(database_url=database_url, **{"trusted_proxy_hops": 1, **overrides})
    return TestClient(create_app(settings), base_url="https://testserver")


def test_behind_a_proxy_failures_are_counted_per_real_client(
    database_url: str, owner: Owner
) -> None:
    with proxied_client(database_url) as client:
        # Every request arrives from the same proxy peer, with a different spoofed
        # first entry, but the proxy-appended address is the same attacker.
        for i in range(10):
            response = client.post(
                "/v1/auth/login",
                json={"email": f"nobody-{i}@example.com", "password": "not the password"},
                headers={"X-Forwarded-For": f"10.9.9.{i}, 203.0.113.7"},
            )
            assert response.status_code == 401

        blocked = client.post(
            "/v1/auth/login",
            json={"email": owner.email, "password": PASSWORD},
            headers={"X-Forwarded-For": "203.0.113.7"},
        )
        other_client = client.post(
            "/v1/auth/login",
            json={"email": owner.email, "password": PASSWORD},
            headers={"X-Forwarded-For": "203.0.113.8"},
        )

    assert blocked.status_code == 429
    # The proxy's own address is not what is counted, so another client is not locked out.
    assert other_client.status_code == 204


def test_login_from_a_listed_owner_origin_is_accepted(database_url: str, owner: Owner) -> None:
    # The dashboard on its own domain reaches the API through a reverse proxy, so
    # the API sees another Host. Its origin is listed, so login works.
    with proxied_client(database_url, owner_origins=["https://App.Example.com/"]) as client:
        response = client.post(
            "/v1/auth/login",
            json={"email": owner.email, "password": PASSWORD},
            headers={"Origin": "https://app.example.com"},
        )
        refused = client.post(
            "/v1/auth/logout",
            headers={"Origin": "https://evil.example"},
        )

    assert response.status_code == 204
    assert refused.status_code == 403
