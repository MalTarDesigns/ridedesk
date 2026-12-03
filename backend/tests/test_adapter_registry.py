from collections.abc import Mapping
from typing import get_args

import pytest
from pydantic import ValidationError

from ridedesk.adapters import registry
from ridedesk.adapters.maps import MockMaps
from ridedesk.adapters.messages import ChannelDisabledError, EmailMessage, SmsMessage
from ridedesk.settings import Settings
from tests.factories import suite_settings

TABLES: dict[str, Mapping[str, object]] = {
    "maps": registry.MAPS,
    "calendar": registry.CALENDAR,
    "email": registry.EMAIL,
    "sms": registry.SMS,
    "payments": registry.PAYMENTS,
    "llm": registry.LLM,
}


@pytest.mark.parametrize("interface", sorted(TABLES))
def test_each_setting_offers_exactly_the_registered_providers(interface: str) -> None:
    annotation = Settings.model_fields[f"{interface}_provider"].annotation

    assert set(get_args(annotation)) == set(TABLES[interface])
    assert "mock" in TABLES[interface]


def test_the_provider_is_chosen_by_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_MAPS_PROVIDER", "mock")

    adapters = registry.build_adapters(Settings(_env_file=None))

    assert isinstance(adapters.maps, MockMaps)


def test_an_unknown_provider_fails_at_startup_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RIDEDESK_MAPS_PROVIDER", "atlas")

    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)

    assert "maps_provider" in str(caught.value)
    assert "'mock'" in str(caught.value)


def test_a_disabled_sender_refuses_every_send() -> None:
    adapters = registry.build_adapters(
        suite_settings(email_provider="disabled", sms_provider="disabled")
    )

    with pytest.raises(ChannelDisabledError, match="email is turned off"):
        adapters.email.send(EmailMessage(to="ana@example.com", subject="s", body="b"))
    with pytest.raises(ChannelDisabledError, match="sms is turned off"):
        adapters.sms.send(SmsMessage(to="+15550100", body="b"))
