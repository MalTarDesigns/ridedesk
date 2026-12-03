"""The shape of one business's configuration.

Defaults come from `verticals/<vertical>.yaml`, and each business's overrides
are merged over them. Every model forbids unknown keys, so a typo fails loudly
instead of being ignored.
"""

import re
from datetime import time
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AnyUrl,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    StrictBool,
    StrictInt,
    UrlConstraints,
    ValidationError,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError

from ridedesk.templates import (
    FORM_FIELDS_SHADOWED,
    STANDARD_VARIABLES,
    TemplateError,
    placeholders,
)

Percent = Annotated[Decimal, Field(ge=0, le=100)]
PLAIN_AMOUNT = re.compile(r"^\d+(\.\d{1,2})?$")


def _plain_amount(value: object) -> object:
    # "1E+12" is a valid Decimal, but no owner types it, and an amount that big
    # overflows the bookings' money columns. Text must be a plain amount.
    if isinstance(value, str) and not PLAIN_AMOUNT.match(value):
        raise ValueError("enter a plain amount like 65 or 65.50")
    return value


# Below 100,000 a price, times hours or miles, stays inside a booking's
# Numeric(10, 2) total for any real trip.
Money = Annotated[
    Decimal,
    BeforeValidator(_plain_amount),
    Field(ge=0, lt=100_000, max_digits=7, decimal_places=2),
]
HttpsUrl = Annotated[AnyUrl, UrlConstraints(allowed_schemes=["https"], max_length=2083)]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# The rule-based flags code computes (ridedesk/flags.py). The config names them
# to set what counts as an unusual request.
FlagKey = Literal["large_group", "last_minute", "long_distance", "after_hours", "missing_info"]

# Every booking needs a time, so every form must ask for one under this key.
PICKUP_AT = "pickup_at"


def _quoted_clock_time(value: object) -> object:
    # YAML reads an unquoted 22:00 as the base-60 number 1320, which would
    # otherwise validate as 00:22. Only accept strings (or real times).
    if isinstance(value, str | time):
        return value
    raise ValueError('write times as quoted "HH:MM" strings')


def _naive(value: time) -> time:
    if value.tzinfo is not None:
        raise ValueError("times must not carry a timezone; the business timezone applies")
    return value


ClockTime = Annotated[time, BeforeValidator(_quoted_clock_time), AfterValidator(_naive)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Contact(Strict):
    phone: str
    email: EmailStr


class OpeningHours(Strict):
    """One day's hours. A close at or before the open runs past midnight into the
    next day, so 18:00 to 02:00 is an overnight shift and 00:00 to 00:00 is 24 hours.
    """

    day: Weekday
    open: ClockTime
    close: ClockTime


class Branding(Strict):
    logo_url: HttpUrl | None = None
    primary_color: str = Field(default="#111111", pattern=r"^#[0-9a-fA-F]{6}$")
    accent_color: str = Field(default="#c9a227", pattern=r"^#[0-9a-fA-F]{6}$")
    # A plain font list. It is written into the widget's CSS, so nothing that could
    # end the declaration (; { } url( or a newline) is allowed.
    font_family: str = Field(default="system-ui", max_length=200, pattern=r"^[A-Za-z0-9 ,'\"-]+$")


class Profile(Strict):
    # The timezone lives on the business record, the one source of truth for it.
    name: str
    contact: Contact
    hours: list[OpeningHours]
    service_area: str
    branding: Branding = Branding()


class VehicleClass(Strict):
    key: Key
    label: str
    passengers: StrictInt = Field(gt=0)
    luggage: StrictInt = Field(ge=0)


class TripType(Strict):
    key: Key
    label: str


class FormField(Strict):
    key: Key
    label: str
    type: Literal["text", "textarea", "address", "datetime", "number", "select", "email", "phone"]
    required: StrictBool = False
    options: list[str] = []


class HourlyPricing(Strict):
    rate: dict[str, Money]
    minimum_hours: StrictInt = Field(ge=1)


class AirportFlatRate(Strict):
    airport: str
    vehicle_class: Key
    amount: Money


class AfterHours(Strict):
    start: ClockTime
    end: ClockTime
    surcharge_percent: Percent


class Pricing(Strict):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    base_fare: dict[str, Money]
    per_mile: Money
    hourly: HourlyPricing
    airport_flat_rates: list[AirportFlatRate] = []
    after_hours: AfterHours | None = None
    gratuity_percent: Percent = Decimal(0)


class Flags(Strict):
    large_group_passengers: StrictInt = Field(gt=0)
    last_minute_hours: StrictInt = Field(ge=0)
    long_distance_miles: StrictInt = Field(gt=0)


class PaymentMethod(Strict):
    key: Key
    kind: Literal["manual", "automatic"]
    display_name: str
    instructions: str
    handle: str | None = None
    # Shown to customers in emails, so only over https.
    qr_image_url: HttpsUrl | None = None
    deposit_percent: Percent = Decimal(0)
    instant: StrictBool = False
    enabled: StrictBool = False


class MessageTemplate(Strict):
    subject: str
    body: str


class Unusual(Strict):
    """Which online requests get an AI draft reply and flag suggestions."""

    # Any of these rule-based flags makes a request unusual.
    flags: list[FlagKey] = []
    # So does anything the customer wrote in a free-text (textarea) field.
    free_text: StrictBool = False


class Agent(Strict):
    tone: str
    instructions: str
    suggestable_flags: list[Key] = []
    actions_needing_approval: list[Key] = []
    unusual: Unusual = Unusual()


# The longest reminder window, a week. It bounds the reminder job's first scan
# over every business's rides.
MAX_REMINDER_HOURS = 168


class Reminders(Strict):
    hours_before: StrictInt = Field(gt=0, le=MAX_REMINDER_HOURS)
    auto_send: StrictBool = False


class Drivers(Strict):
    # The dashboard warns about a live ride with no driver this close to pickup.
    warning_hours: StrictInt = Field(default=24, gt=0)


class Reports(Strict):
    metrics: list[Key]


# An Origin header as browsers send it: scheme, lower-case host, optional port.
Origin = Annotated[str, Field(pattern=r"^https?://[a-z0-9.-]+(:[0-9]{1,5})?$", max_length=255)]


class Widget(Strict):
    # Websites allowed to call the public booking API from a browser (CORS).
    allowed_origins: list[Origin] = []
    # Online requests a business takes in 24 hours before the API answers 429,
    # so a flood cannot bury the owner's inbox. His own phone bookings do not count.
    daily_booking_limit: StrictInt = Field(default=200, gt=0)


class BusinessConfig(Strict):
    placeholder: StrictBool = False
    profile: Profile
    vehicle_classes: list[VehicleClass] = Field(min_length=1)
    trip_types: list[TripType] = Field(min_length=1)
    form_fields: list[FormField] = Field(min_length=1)
    pricing: Pricing
    flags: Flags
    payment_methods: list[PaymentMethod]
    templates: dict[Key, MessageTemplate]
    agent: Agent
    reminders: Reminders
    reports: Reports
    drivers: Drivers = Drivers()
    widget: Widget = Widget()

    @model_validator(mode="after")
    def _check_references(self) -> Self:
        # Rules that span sections, raised with their own field paths so a form
        # can point at the exact field. They run however the model is built.
        if problems := reference_problems(self):
            raise ValidationError.from_exception_data(
                "BusinessConfig",
                [
                    InitErrorDetails(
                        type=PydanticCustomError("config_reference", message),
                        loc=path,
                        input=None,
                    )
                    for path, message in problems
                ],
            )
        return self


FieldPath = tuple[str | int, ...]


def reference_problems(config: BusinessConfig) -> list[tuple[FieldPath, str]]:
    """Rules that span sections, each reported at the path a form can point to."""
    problems: list[tuple[FieldPath, str]] = []

    for section, keys in {
        "vehicle_classes": [v.key for v in config.vehicle_classes],
        "trip_types": [t.key for t in config.trip_types],
        "form_fields": [f.key for f in config.form_fields],
        "payment_methods": [p.key for p in config.payment_methods],
    }.items():
        for index, key in enumerate(keys):
            if key in keys[:index]:
                problems.append(((section, index, "key"), f"duplicate key {key!r}"))

    known = {v.key for v in config.vehicle_classes}
    for path, prices in {
        ("pricing", "base_fare"): config.pricing.base_fare,
        ("pricing", "hourly", "rate"): config.pricing.hourly.rate,
    }.items():
        for key in sorted(set(prices) - known):
            problems.append(((*path, key), f"unknown vehicle class {key!r}"))
        for key in sorted(known - set(prices)):
            problems.append((path, f"missing a price for vehicle class {key!r}"))
    for index, rate in enumerate(config.pricing.airport_flat_rates):
        if rate.vehicle_class not in known:
            problems.append(
                (
                    ("pricing", "airport_flat_rates", index, "vehicle_class"),
                    f"unknown vehicle class {rate.vehicle_class!r}",
                )
            )

    if not any(
        f.key == PICKUP_AT and f.type == "datetime" and f.required for f in config.form_fields
    ):
        problems.append(
            (("form_fields",), f"needs a required datetime field with key {PICKUP_AT!r}")
        )
    for index, form_field in enumerate(config.form_fields):
        if form_field.type == "select" and not form_field.options:
            problems.append((("form_fields", index, "options"), "a select field needs options"))

    days = [h.day for h in config.profile.hours]
    for index, hours in enumerate(config.profile.hours):
        if hours.day in days[:index]:
            problems.append((("profile", "hours", index, "day"), f"duplicate day {hours.day!r}"))

    # A form field named like a standard variable would have its value silently
    # replaced in every message, so only the deliberate overlaps are allowed.
    for index, form_field in enumerate(config.form_fields):
        if form_field.key in STANDARD_VARIABLES - FORM_FIELDS_SHADOWED:
            problems.append(
                (
                    ("form_fields", index, "key"),
                    f"{form_field.key!r} is a standard template variable; choose another key",
                )
            )

    # A template may only ask for what a booking supplies, so a typo fails when
    # the config is loaded or saved, not when a message is sent.
    variables = STANDARD_VARIABLES | {f.key for f in config.form_fields}
    for kind, template in config.templates.items():
        for part, text in (("subject", template.subject), ("body", template.body)):
            path = ("templates", kind, part)
            try:
                names = placeholders(text)
            except TemplateError as error:
                problems.append((path, str(error)))
                continue
            for name in dict.fromkeys(n for n in names if n not in variables):
                problems.append(
                    (path, f"unknown variable {name!r}; use one of {', '.join(sorted(variables))}")
                )

    return problems
