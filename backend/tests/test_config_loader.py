import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ridedesk.config import ConfigError
from ridedesk.config.errors import StaleConfigError
from ridedesk.config.loader import (
    deep_merge,
    load_vertical,
    resolve_config,
    resolve_config_version,
    save_overrides,
)
from ridedesk.models import Business, BusinessConfigOverride
from tests.factories import minimal_config


@pytest.fixture
def verticals_dir(tmp_path: Path) -> Path:
    (tmp_path / "test_vertical.yaml").write_text(yaml.safe_dump(minimal_config()))
    return tmp_path


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as db:
        yield db
        db.rollback()
    engine.dispose()


@pytest.fixture
def business(session: Session) -> Business:
    business = Business(
        slug=f"test-{uuid.uuid4().hex[:8]}",
        name="Test Rides",
        timezone="America/New_York",
        vertical="test_vertical",
    )
    session.add(business)
    session.flush()
    return business


def test_deep_merge_merges_mappings_and_replaces_lists() -> None:
    base: dict[str, Any] = {"pricing": {"per_mile": "3", "currency": "USD"}, "trip_types": [1, 2]}
    override = {"pricing": {"per_mile": "4"}, "trip_types": [3]}

    assert deep_merge(base, override) == {
        "pricing": {"per_mile": "4", "currency": "USD"},
        "trip_types": [3],
    }
    assert base["pricing"]["per_mile"] == "3"  # inputs are not mutated


def test_an_invalid_vertical_file_names_the_file_and_field(verticals_dir: Path) -> None:
    data = minimal_config()
    data["flags"]["long_distance_miles"] = -5
    (verticals_dir / "broken.yaml").write_text(yaml.safe_dump(data))

    with pytest.raises(ConfigError) as caught:
        load_vertical("broken", verticals_dir)

    assert str(caught.value).startswith("broken.yaml:")
    assert "flags.long_distance_miles" in str(caught.value)


def test_a_business_without_overrides_gets_the_vertical_defaults(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    config = resolve_config(session, business, verticals_dir)

    assert config.pricing.per_mile == Decimal("3.00")


def test_stored_overrides_merge_over_the_defaults(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    save_overrides(session, business, {"pricing": {"per_mile": "4.25"}}, verticals_dir)

    config = resolve_config(session, business, verticals_dir)

    assert config.pricing.per_mile == Decimal("4.25")
    assert config.pricing.currency == "USD"  # untouched defaults survive


def test_an_invalid_override_is_rejected_and_nothing_is_stored(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    with pytest.raises(ConfigError) as caught:
        save_overrides(session, business, {"pricing": {"per_mile": "free"}}, verticals_dir)

    assert "pricing.per_mile" in str(caught.value)
    stored = session.scalars(
        select(BusinessConfigOverride).where(BusinessConfigOverride.business_id == business.id)
    ).all()
    assert stored == []


def test_saving_again_replaces_the_previous_overrides(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    save_overrides(session, business, {"pricing": {"per_mile": "4.25"}}, verticals_dir)
    save_overrides(session, business, {"pricing": {"gratuity_percent": "18"}}, verticals_dir)

    config = resolve_config(session, business, verticals_dir)

    assert config.pricing.per_mile == Decimal("3.00")
    assert config.pricing.gratuity_percent == Decimal("18")


def test_overrides_are_stored_in_json_form(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    save_overrides(session, business, {"pricing": {"per_mile": Decimal("4.10")}}, verticals_dir)

    stored = session.scalars(
        select(BusinessConfigOverride.data).where(BusinessConfigOverride.business_id == business.id)
    ).one()
    assert stored == {"pricing": {"per_mile": "4.10"}}
    assert resolve_config(session, business, verticals_dir).pricing.per_mile == Decimal("4.10")


def test_a_vertical_name_cannot_reach_outside_the_folder(verticals_dir: Path) -> None:
    with pytest.raises(ConfigError):
        load_vertical("../secrets", verticals_dir)


@pytest.mark.parametrize(
    ("overrides", "path", "message"),
    [
        ({"pricing": {"per_mile": "free"}}, ("pricing", "per_mile"), "valid decimal"),
        # Cross-section rules carry their own path too.
        (
            {"pricing": {"base_fare": {"van": "10.00"}}},
            ("pricing", "base_fare", "van"),
            "unknown vehicle class 'van'",
        ),
    ],
)
def test_an_invalid_override_names_each_field_by_path(
    session: Session,
    business: Business,
    verticals_dir: Path,
    overrides: dict[str, Any],
    path: tuple[str, ...],
    message: str,
) -> None:
    with pytest.raises(ConfigError) as caught:
        save_overrides(session, business, overrides, verticals_dir)

    assert [m for p, m in caught.value.fields if p == path and message in m]


def test_a_business_without_overrides_is_at_version_zero(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    _, version = resolve_config_version(session, business, verticals_dir)

    assert version == 0


def test_each_save_moves_the_version_on(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    save_overrides(session, business, {"pricing": {"per_mile": "4.25"}}, verticals_dir)
    save_overrides(
        session, business, {"pricing": {"per_mile": "4.50"}}, verticals_dir, expected_version=1
    )

    config, version = resolve_config_version(session, business, verticals_dir)

    assert (config.pricing.per_mile, version) == (Decimal("4.50"), 2)


@pytest.mark.parametrize("stale", [0, 2])
def test_a_save_from_a_stale_version_is_refused_and_changes_nothing(
    session: Session, business: Business, verticals_dir: Path, stale: int
) -> None:
    # Another tab saved version 1 after this one loaded its config.
    save_overrides(session, business, {"pricing": {"per_mile": "4.25"}}, verticals_dir)

    with pytest.raises(StaleConfigError):
        save_overrides(
            session,
            business,
            {"pricing": {"per_mile": "9.99"}},
            verticals_dir,
            expected_version=stale,
        )

    config, version = resolve_config_version(session, business, verticals_dir)
    assert (config.pricing.per_mile, version) == (Decimal("4.25"), 1)


def test_the_first_save_from_version_zero_creates_version_one(
    session: Session, business: Business, verticals_dir: Path
) -> None:
    save_overrides(
        session, business, {"pricing": {"per_mile": "4.25"}}, verticals_dir, expected_version=0
    )

    assert resolve_config_version(session, business, verticals_dir)[1] == 1
