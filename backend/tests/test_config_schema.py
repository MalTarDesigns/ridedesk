from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from ridedesk.config import BusinessConfig, ConfigError, validate_config
from tests.factories import minimal_config


def test_a_valid_config_parses_money_as_decimal() -> None:
    config = validate_config(minimal_config(), source="test")

    assert isinstance(config, BusinessConfig)
    assert config.pricing.per_mile == Decimal("3.00")


def test_an_unknown_key_is_rejected_by_its_path() -> None:
    data = minimal_config()
    data["pricing"]["per_miles"] = "3.00"  # typo

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "pricing.per_miles" in str(caught.value)


def test_a_bad_type_names_the_field_and_the_source() -> None:
    data = minimal_config()
    data["pricing"]["per_mile"] = "three dollars"

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="car_service.yaml")

    message = str(caught.value)
    assert message.startswith("car_service.yaml:")
    assert "pricing.per_mile" in message


def test_base_fare_must_name_known_vehicle_classes() -> None:
    data = minimal_config()
    data["pricing"]["base_fare"]["limo"] = "90.00"

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == ["pricing.base_fare.limo: unknown vehicle class 'limo'"]


def test_every_vehicle_class_needs_a_base_fare_and_an_hourly_rate() -> None:
    data = minimal_config()
    data["vehicle_classes"].append({"key": "suv", "label": "SUV", "passengers": 6, "luggage": 6})

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == [
        "pricing.base_fare: missing a price for vehicle class 'suv'",
        "pricing.hourly.rate: missing a price for vehicle class 'suv'",
    ]


def test_an_unquoted_yaml_time_is_rejected_not_misread() -> None:
    data = minimal_config()
    data["profile"]["hours"][0]["close"] = yaml.safe_load("close: 22:00")["close"]  # 1320

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "profile.hours.0.close" in str(caught.value)


def test_a_time_with_a_timezone_is_rejected() -> None:
    data = minimal_config()
    data["pricing"]["after_hours"]["start"] = "22:00+05:00"

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "pricing.after_hours.start" in str(caught.value)


def test_overnight_and_24_hour_days_are_allowed() -> None:
    data = minimal_config()
    data["profile"]["hours"] = [
        {"day": "fri", "open": "18:00", "close": "02:00"},
        {"day": "sat", "open": "00:00", "close": "00:00"},
    ]

    config = validate_config(data, source="test")

    assert [h.day for h in config.profile.hours] == ["fri", "sat"]


def test_each_day_appears_once() -> None:
    data = minimal_config()
    data["profile"]["hours"].append({"day": "mon", "open": "08:00", "close": "12:00"})

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == ["profile.hours.1.day: duplicate day 'mon'"]


def test_the_rules_hold_even_when_the_model_is_built_directly() -> None:
    data = minimal_config()
    data["pricing"]["base_fare"]["limo"] = "90.00"

    with pytest.raises(ValidationError) as caught:
        BusinessConfig.model_validate(data)

    assert caught.value.errors()[0]["loc"] == ("pricing", "base_fare", "limo")


def test_a_select_field_needs_options() -> None:
    data = minimal_config()
    data["form_fields"].append({"key": "vehicle", "label": "Vehicle", "type": "select"})

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == ["form_fields.3.options: a select field needs options"]


def test_numbers_and_switches_are_not_coerced_from_other_types() -> None:
    data = minimal_config()
    data["flags"]["large_group_passengers"] = True
    data["reminders"]["auto_send"] = "yes"

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "flags.large_group_passengers" in str(caught.value)
    assert "reminders.auto_send" in str(caught.value)


def test_form_field_keys_must_be_unique() -> None:
    data = minimal_config()
    data["form_fields"].append(dict(data["form_fields"][0]))

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == ["form_fields.3.key: duplicate key 'pickup'"]


@pytest.mark.parametrize(
    "change",
    [
        {"key": "when"},  # no pickup_at at all
        {"type": "text"},  # not a datetime
        {"required": False},  # optional
    ],
)
def test_every_form_asks_for_a_required_pickup_time(change: dict[str, object]) -> None:
    data = minimal_config()
    data["form_fields"][1].update(change)

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == [
        "form_fields: needs a required datetime field with key 'pickup_at'"
    ]


def test_percentages_must_be_between_0_and_100() -> None:
    data = minimal_config()
    data["pricing"]["gratuity_percent"] = "120"

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "pricing.gratuity_percent" in str(caught.value)


def test_the_car_service_defaults_are_valid_and_marked_placeholder() -> None:
    path = Path(__file__).resolve().parent.parent / "verticals" / "car_service.yaml"
    config = validate_config(yaml.safe_load(path.read_text()), source=path.name)

    assert config.placeholder is True
    assert {v.key for v in config.vehicle_classes} == {"sedan", "suv", "sprinter"}
    assert config.drivers.warning_hours == 24


def test_templates_may_use_form_fields_and_standard_variables() -> None:
    data = minimal_config()
    data["templates"]["confirmation"] = {
        "subject": "{business_name}: ride {booking_number}",
        "body": "From {pickup} at {pickup_time}. {notes} Total {quote_total}.",
    }

    validate_config(data, source="test")


def test_a_template_asking_for_an_unknown_variable_is_rejected_by_its_path() -> None:
    data = minimal_config()
    data["templates"]["confirmation"] = {"subject": "Hi {customer}", "body": "{pickup}"}

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    [problem] = caught.value.problems
    assert problem.startswith("templates.confirmation.subject: unknown variable 'customer'")
    assert "business_name" in problem  # the message lists what is available
    assert "pickup" in problem


def test_a_malformed_template_is_rejected_by_its_path() -> None:
    data = minimal_config()
    data["templates"]["confirmation"]["body"] = "Total {quote_total:>10}"

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == [
        "templates.confirmation.body: {quote_total:>10} is not a plain variable name"
    ]


@pytest.mark.parametrize("key", ["booking_number", "quote_total", "business_name"])
def test_a_form_field_may_not_take_a_standard_template_variables_name(key: str) -> None:
    # Its value would be silently replaced in every message.
    data = minimal_config()
    data["form_fields"].append({"key": key, "label": "Clash", "type": "text"})

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert caught.value.problems == [
        f"form_fields.3.key: {key!r} is a standard template variable; choose another key"
    ]


def test_pickup_at_is_both_a_form_field_and_a_standard_variable() -> None:
    # Allowed on purpose: templates get the pickup time formatted in the business timezone.
    validate_config(minimal_config(), source="test")


def test_the_no_driver_warning_defaults_to_24_hours() -> None:
    # Optional, so configs written before drivers existed stay valid.
    assert validate_config(minimal_config(), source="test").drivers.warning_hours == 24


def test_the_no_driver_warning_window_must_be_positive() -> None:
    data = minimal_config()
    data["drivers"] = {"warning_hours": 0}

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "drivers.warning_hours" in str(caught.value)


def test_unusual_rules_default_to_none() -> None:
    config = validate_config(minimal_config(), source="test")

    assert config.agent.unusual.flags == []
    assert config.agent.unusual.free_text is False


def test_unusual_rules_name_rule_based_flags_only() -> None:
    data = minimal_config()
    data["agent"]["unusual"] = {"flags": ["large_group", "wedding"], "free_text": True}

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "agent.unusual.flags.1" in str(caught.value)


def test_the_contact_email_must_be_an_email_address() -> None:
    data = minimal_config()
    data["profile"]["contact"]["email"] = "bookings at example dot com"

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert [p for p in caught.value.problems if p.startswith("profile.contact.email:")]


@pytest.mark.parametrize("amount", ["1E+12", "1e2", "10000000", "100000", "12.345", "-1", "", " 5"])
def test_a_price_must_be_a_plain_bounded_amount(amount: str) -> None:
    # Exponents and huge values would overflow the bookings' money columns later.
    data = minimal_config()
    data["pricing"]["per_mile"] = amount

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert [p for p in caught.value.problems if p.startswith("pricing.per_mile:")]


@pytest.mark.parametrize("amount", ["0", "65", "65.5", "65.50", "99999.99", 65, Decimal("3.10")])
def test_a_plain_price_up_to_the_limit_is_accepted(amount: object) -> None:
    data = minimal_config()
    data["pricing"]["per_mile"] = amount

    assert validate_config(data, source="test").pricing.per_mile == Decimal(str(amount))


def test_the_widget_allows_no_other_origins_by_default() -> None:
    config = validate_config(minimal_config(), source="test")

    assert config.widget.allowed_origins == []


@pytest.mark.parametrize(
    "origin", ["https://justifiedtransport.com", "http://localhost:8080", "https://a.b-c.example"]
)
def test_an_allowed_origin_is_a_scheme_and_host(origin: str) -> None:
    data = minimal_config()
    data["widget"] = {"allowed_origins": [origin]}

    assert validate_config(data, source="test").widget.allowed_origins == [origin]


@pytest.mark.parametrize(
    "origin",
    [
        "justifiedtransport.com",  # no scheme
        "https://justifiedtransport.com/",  # a path, so it never equals an Origin header
        "https://justifiedtransport.com/book",
        "https://JustifiedTransport.com",  # browsers send the host in lower case
        "ftp://justifiedtransport.com",
        "*",
    ],
)
def test_an_origin_with_a_path_or_no_scheme_is_rejected(origin: str) -> None:
    data = minimal_config()
    data["widget"] = {"allowed_origins": [origin]}

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "widget.allowed_origins.0" in str(caught.value)


@pytest.mark.parametrize(
    "font", ["system-ui", "Inter, system-ui, sans-serif", "'Playfair Display', Georgia, serif"]
)
def test_a_font_family_is_a_plain_font_list(font: str) -> None:
    data = minimal_config()
    data["profile"]["branding"] = {"font_family": font}

    assert validate_config(data, source="test").profile.branding.font_family == font


@pytest.mark.parametrize(
    "font",
    [
        "Inter; background: url(https://evil.example/x)",  # breaks out of the declaration
        "Inter } :host { display: none",
        "Inter\nsans-serif",
        "a" * 201,
        "",
    ],
)
def test_a_font_family_that_is_not_a_plain_font_list_is_rejected(font: str) -> None:
    data = minimal_config()
    data["profile"]["branding"] = {"font_family": font}

    with pytest.raises(ConfigError) as caught:
        validate_config(data, source="test")

    assert "profile.branding.font_family" in str(caught.value)


@pytest.mark.parametrize(("hours", "valid"), [(168, True), (169, False), (0, False)])
def test_the_reminder_window_is_at_most_a_week(hours: int, valid: bool) -> None:
    # The reminder job's first scan reads rides up to the longest window only.
    data = minimal_config()
    data["reminders"]["hours_before"] = hours

    if valid:
        assert validate_config(data, source="test").reminders.hours_before == hours
    else:
        with pytest.raises(ConfigError, match=r"reminders\.hours_before"):
            validate_config(data, source="test")
