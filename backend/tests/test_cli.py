import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from ridedesk.auth import verify_password
from ridedesk.cli import DEMO_SLUG, config_failures, main
from ridedesk.config.loader import load_vertical
from ridedesk.models import Business, BusinessConfigOverride, Owner
from ridedesk.settings import Settings
from tests.factories import suite_settings

PASSWORD = "a long cli password"  # noqa: S105  (a test fixture, not a secret)


@pytest.fixture
def settings(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("RIDEDESK_OWNER_PASSWORD", PASSWORD)
    return suite_settings(database_url=database_url)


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


def test_create_owner_refuses_an_email_that_already_owns_a_business(
    settings: Settings, business: Business, db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    email = f"boss-{uuid.uuid4().hex[:6]}@example.com"
    assert main(["create-owner", "--business", business.slug, "--email", email], settings) == 0
    other = Business(
        slug=f"cli-{uuid.uuid4().hex[:8]}", name="Other", timezone="UTC", vertical="car_service"
    )
    db.add(other)
    db.commit()

    code = main(["create-owner", "--business", other.slug, "--email", email.upper()], settings)

    assert code == 1
    assert "already owns a business" in capsys.readouterr().err


@pytest.mark.parametrize("email", ["not-an-email", "a@b", "two words@example.com", "@example.com"])
def test_create_owner_rejects_an_invalid_email(
    settings: Settings, business: Business, email: str, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["create-owner", "--business", business.slug, "--email", email], settings)

    assert code == 1
    assert "valid email" in capsys.readouterr().err


SEED = ["seed-demo", "--email", "demo-owner@example.com", "--vertical", "car_service"]


def test_seed_demo_creates_the_demo_business_and_owner_once(
    settings: Settings, db: Session
) -> None:
    assert main(SEED, settings) == 0
    assert main(SEED, settings) == 0

    business = db.scalars(select(Business).where(Business.slug == DEMO_SLUG)).one()
    owners = db.scalar(select(func.count()).where(Owner.business_id == business.id))
    assert owners == 1


def test_seed_demo_names_the_business_from_its_vertical(settings: Settings, db: Session) -> None:
    assert main(SEED, settings) == 0

    business = db.scalars(select(Business).where(Business.slug == DEMO_SLUG)).one()
    # The dashboard header then shows the same name as the widget.
    assert business.name == load_vertical("car_service", settings.verticals_dir).profile.name


def test_seed_demo_refuses_an_unknown_vertical(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["seed-demo", "--vertical", "no_such_vertical"], settings)

    assert code == 1
    assert "no_such_vertical" in capsys.readouterr().err


def test_check_configs_names_each_business_whose_merged_config_fails(
    settings: Settings, db: Session, business: Business, capsys: pytest.CaptureFixture[str]
) -> None:
    # Stored before the contact email was checked: written directly, as old data would be.
    broken = Business(
        slug=f"cli-{uuid.uuid4().hex[:8]}",
        name="Old Rides",
        timezone="America/Chicago",
        vertical="car_service",
    )
    db.add(broken)
    db.flush()
    db.add(
        BusinessConfigOverride(
            business_id=broken.id, data={"profile": {"contact": {"email": "bookings at old"}}}
        )
    )
    db.commit()

    code = main(["check-configs"], settings)

    assert code == 1
    err = capsys.readouterr().err
    assert f"{broken.slug}: " in err
    assert "profile.contact.email" in err
    assert business.slug not in err  # a valid config is not reported


def test_config_failures_is_empty_when_every_config_is_valid(
    settings: Settings, db: Session, business: Business
) -> None:
    assert config_failures(db, [business], settings.verticals_dir) == []
