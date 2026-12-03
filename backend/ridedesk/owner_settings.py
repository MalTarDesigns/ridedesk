"""The parts of a business's config its owner edits on the Settings page.

v1 Settings covers four sections and nothing else: prices, payment method
handles, business hours and message templates. A save writes them into the
business's stored overrides, which are validated as a whole merged config
before anything is written, and only if nobody saved since the form loaded.

Lists replace whole when overrides merge, so a save stores each section in
full. Once the owner saves, these sections are his: later changes to the
vertical's defaults for them no longer reach his business. Every other
section still follows the vertical, and overrides outside these four are kept.
"""

import copy
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, StrictBool, StringConstraints
from sqlalchemy.orm import Session

from ridedesk.config.errors import ConfigError, FieldPath, StaleConfigError
from ridedesk.config.loader import resolve_config_version, save_overrides, stored_overrides
from ridedesk.config.schema import (
    BusinessConfig,
    Key,
    MessageTemplate,
    OpeningHours,
    Pricing,
    Strict,
)
from ridedesk.models import Business


def _blank_to_none(value: str | None) -> str | None:
    return value or None


Handle = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None,
    AfterValidator(_blank_to_none),
]


def _one_line(value: str) -> str:
    # A line break in an email subject could add a header.
    if "\r" in value or "\n" in value:
        raise ValueError("keep the subject on one line")
    return value


Subject = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_one_line),
]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]


class PaymentHandle(Strict):
    """What the owner may change about one payment method."""

    key: Key
    handle: Handle = None
    enabled: StrictBool


class TemplateText(Strict):
    subject: Subject
    body: Body


class SettingsUpdate(Strict):
    """A Settings save. Any other section or field is rejected by name."""

    # The version the form loaded. A save from an older one is refused.
    version: int = Field(ge=0)
    pricing: Pricing
    hours: list[OpeningHours]
    payment_methods: list[PaymentHandle]
    templates: dict[Key, TemplateText]


class VehicleClassLabel(BaseModel):
    key: str
    label: str


class PaymentMethodSettings(BaseModel):
    key: str
    display_name: str
    kind: Literal["manual", "automatic"]
    handle: str | None
    enabled: bool


class OwnerSettings(BaseModel):
    """The four sections as the form shows them, plus labels it needs."""

    version: int
    vehicle_classes: list[VehicleClassLabel]
    pricing: Pricing
    hours: list[OpeningHours]
    payment_methods: list[PaymentMethodSettings]
    templates: dict[str, MessageTemplate]


class SettingsError(ValueError):
    """A rejected save, with each problem at its path in the request body."""

    def __init__(self, fields: list[tuple[FieldPath, str]]) -> None:
        self.fields = fields
        super().__init__("; ".join(f"{path}: {message}" for path, message in fields))


def read_settings(session: Session, business: Business, verticals_dir: Path) -> OwnerSettings:
    config, version = resolve_config_version(session, business, verticals_dir)
    return _settings(config, version)


def save_settings(
    session: Session, business: Business, update: SettingsUpdate, verticals_dir: Path
) -> OwnerSettings:
    """Validate and store a Settings save. Nothing is written when it fails.

    Raises `SettingsError` for a value the config rejects, and the loader's
    `StaleConfigError` when another save happened since `update.version`.
    """
    current, version = resolve_config_version(session, business, verticals_dir)
    # A stale tab is told to reload before anything else, since the values it
    # would be asked to fix may already have changed. The save itself still
    # compares the version in SQL, which covers a save landing in between.
    if version != update.version:
        raise StaleConfigError(f"{business.slug} config is at version {version}")
    if problems := _out_of_scope(current, update):
        raise SettingsError(problems)

    stored = stored_overrides(session, business)
    data: dict[str, Any] = copy.deepcopy(stored.data) if stored else {}
    data["pricing"] = update.pricing.model_dump(mode="json")
    data.setdefault("profile", {})["hours"] = [h.model_dump(mode="json") for h in update.hours]
    edits = {item.key: item for item in update.payment_methods}
    data["payment_methods"] = [
        method.model_dump(mode="json")
        | (
            {"handle": edits[method.key].handle, "enabled": edits[method.key].enabled}
            if method.key in edits
            else {}
        )
        for method in current.payment_methods
    ]
    data["templates"] = {
        key: (update.templates.get(key) or template).model_dump(mode="json")
        for key, template in current.templates.items()
    }

    try:
        config = save_overrides(
            session, business, data, verticals_dir, expected_version=update.version
        )
    except ConfigError as error:
        raise SettingsError(
            [(_request_path(path, current, update), message) for path, message in error.fields]
        ) from error
    return _settings(config, update.version + 1)


def _settings(config: BusinessConfig, version: int) -> OwnerSettings:
    return OwnerSettings(
        version=version,
        vehicle_classes=[
            VehicleClassLabel(key=v.key, label=v.label) for v in config.vehicle_classes
        ],
        pricing=config.pricing,
        hours=config.profile.hours,
        payment_methods=[
            PaymentMethodSettings(
                key=m.key,
                display_name=m.display_name,
                kind=m.kind,
                handle=m.handle,
                enabled=m.enabled,
            )
            for m in config.payment_methods
        ],
        templates=config.templates,
    )


def _out_of_scope(current: BusinessConfig, update: SettingsUpdate) -> list[tuple[FieldPath, str]]:
    """Changes Settings does not make: the currency, payment method keys, new templates."""
    problems: list[tuple[FieldPath, str]] = []
    if update.pricing.currency != current.pricing.currency:
        problems.append((("pricing", "currency"), "the currency cannot be changed in Settings"))

    known_methods = {m.key for m in current.payment_methods}
    seen: set[str] = set()
    for index, item in enumerate(update.payment_methods):
        if item.key not in known_methods:
            problems.append(
                (("payment_methods", index, "key"), f"unknown payment method {item.key!r}")
            )
        elif item.key in seen:
            problems.append(
                (("payment_methods", index, "key"), f"payment method {item.key!r} is listed twice")
            )
        seen.add(item.key)
    # Payment records refer to methods by key, so none may be renamed or removed.
    for key in sorted(known_methods - seen):
        problems.append((("payment_methods",), f"missing payment method {key!r}"))

    for key in update.templates:
        if key not in current.templates:
            problems.append((("templates", key), f"unknown message template {key!r}"))
    return problems


def _request_path(path: FieldPath, current: BusinessConfig, update: SettingsUpdate) -> FieldPath:
    """Where a problem in the merged config sits in the Settings request."""
    match path:
        case ("profile", "hours", *rest):
            return ("hours", *rest)
        case ("payment_methods", int(index), *rest) if index < len(current.payment_methods):
            # The stored list follows the config's order; the request may not.
            key = current.payment_methods[index].key
            sent = [item.key for item in update.payment_methods]
            return ("payment_methods", sent.index(key), *rest) if key in sent else (path[0],)
        case _:
            return path
