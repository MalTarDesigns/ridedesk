"""What the embedded booking widget needs to draw itself, and nothing else."""

from fastapi import APIRouter, status
from pydantic import BaseModel, HttpUrl

from ridedesk.api.deps import ConfigDep
from ridedesk.config.schema import BusinessConfig, FormField
from ridedesk.quoting import TripDetails

router = APIRouter(tags=["widget"])


class PublicBranding(BaseModel):
    logo_url: HttpUrl | None
    primary_color: str
    accent_color: str
    font_family: str


class PublicOption(BaseModel):
    value: str
    label: str


class PublicFormField(BaseModel):
    key: str
    label: str
    type: str
    required: bool
    options: list[PublicOption]


class PublicConfig(BaseModel):
    """Built field by field from the config, never dumped from it, so a new
    config section cannot reach the public by accident."""

    name: str
    branding: PublicBranding
    form_fields: list[PublicFormField]
    # The form keys the quote endpoint reads, so the widget can ask for an
    # estimate without knowing how pricing works.
    quote_fields: list[str]


def _option_labels(config: BusinessConfig) -> dict[str, dict[str, str]]:
    """Labels for the selects whose options are keys of another config section."""
    return {
        "vehicle_class": {v.key: v.label for v in config.vehicle_classes},
        "trip_type": {t.key: t.label for t in config.trip_types},
    }


def _public_field(form_field: FormField, labels: dict[str, dict[str, str]]) -> PublicFormField:
    known = labels.get(form_field.key, {})
    return PublicFormField(
        key=form_field.key,
        label=form_field.label,
        type=form_field.type,
        required=form_field.required,
        options=[PublicOption(value=o, label=known.get(o, o)) for o in form_field.options],
    )


@router.get(
    "/businesses/{business_id}/public-config",
    response_model=PublicConfig,
    responses={status.HTTP_404_NOT_FOUND: {"description": "No business with that id"}},
)
def get_public_config(config: ConfigDep) -> PublicConfig:
    """The business's name, branding and booking form, for the website widget.

    Public: no prices, payment details, contact details or message templates.
    """
    branding = config.profile.branding
    labels = _option_labels(config)
    return PublicConfig(
        name=config.profile.name,
        branding=PublicBranding(**branding.model_dump()),
        form_fields=[_public_field(f, labels) for f in config.form_fields],
        quote_fields=[f.key for f in config.form_fields if f.key in TripDetails.model_fields],
    )
