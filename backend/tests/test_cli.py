import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from ridedesk.auth import verify_password
from ridedesk.cli import DEMO_SLUG, main
from ridedesk.models import Business, Owner
from ridedesk.settings import Settings

PASSWORD = "a long cli password"  # noqa: S105  (a test fixture, not a secret)


@pytest.fixture
def settings(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("RIDEDESK_OWNER_PASSWORD", PASSWORD)
    return Settings(database_url=database_url)


@pytest.fixture
def db(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def business(db: Session) -> Business:
    business = Business(
        slug=f"cli-{uuid.uuid4().hex[:8]}",
        name="Cli Rides",
        timezone="America/Chicago",
        vertical="car_service",
    )
    db.add(business)
    db.commit()
    return business


def test_create_owner_stores_a_hashed_password(
    settings: Settings, business: Business, db: Session
) -> None:
    email = f"Boss-{uuid.uuid4().hex[:6]}@Example.com"

    code = main(["create-owner", "--business", business.slug, "--email", email], settings)

    assert code == 0
    owner = db.scalars(select(Owner).where(Owner.business_id == business.id)).one()
    assert owner.email == email.lower()
    assert verify_password(PASSWORD, owner.password_hash)


def test_create_owner_refuses_a_second_owner(
    settings: Settings, business: Business, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["create-owner", "--business", business.slug, "--email"]
    assert main([*args, f"a-{uuid.uuid4().hex[:6]}@example.com"], settings) == 0

    assert main([*args, f"b-{uuid.uuid4().hex[:6]}@example.com"], settings) == 1
    assert "already has an owner" in capsys.readouterr().err


def test_create_owner_rejects_an_unknown_business(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        ["create-owner", "--business", "no-such-slug", "--email", "x@example.com"], settings
    )

    assert code == 1
    assert "No business with slug 'no-such-slug'" in capsys.readouterr().err


def test_create_owner_rejects_a_short_password(
    settings: Settings,
    business: Business,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("RIDEDESK_OWNER_PASSWORD", "short")

    code = main(["create-owner", "--business", business.slug, "--email", "x@example.com"], settings)

    assert code == 1
    assert "at least 12 characters" in capsys.readouterr().err


SEED = ["seed-demo", "--email", "demo-owner@example.com", "--vertical", "car_service"]


def test_seed_demo_creates_the_demo_business_and_owner_once(
    settings: Settings, db: Session
) -> None:
    assert main(SEED, settings) == 0
    assert main(SEED, settings) == 0

    business = db.scalars(select(Business).where(Business.slug == DEMO_SLUG)).one()
    owners = db.scalar(select(func.count()).where(Owner.business_id == business.id))
    assert owners == 1
