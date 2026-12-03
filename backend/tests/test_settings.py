import pytest
from pydantic import ValidationError

from ridedesk.settings import Settings


def test_mocks_are_fine_outside_production() -> None:
    settings = Settings(_env_file=None)

    assert settings.env == "development"
    assert settings.email_provider == "mock"


def test_production_refuses_mock_email_and_sms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")

    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)

    assert (
        "RIDEDESK_ENV=production refuses mock providers: "
        "RIDEDESK_EMAIL_PROVIDER, RIDEDESK_SMS_PROVIDER"
    ) in str(caught.value)


def test_production_names_only_the_providers_still_on_mock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "resend")

    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)

    assert "refuses mock providers: RIDEDESK_SMS_PROVIDER" in str(caught.value)


def test_the_resend_key_is_kept_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_RESEND_API_KEY", "re_do_not_print")

    settings = Settings(_env_file=None)

    assert "re_do_not_print" not in repr(settings)


def test_production_accepts_disabled_email_and_sms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "disabled")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")

    settings = Settings(_env_file=None)

    assert (settings.email_provider, settings.sms_provider) == ("disabled", "disabled")


def test_production_accepts_real_email_with_sms_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")

    assert Settings(_env_file=None).sms_provider == "disabled"
