import pytest
from pydantic import ValidationError

from ridedesk.adapters.messages import MockEmail
from ridedesk.adapters.registry import build_adapters
from ridedesk.settings import Settings
from tests.factories import suite_settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # These tests read the environment on purpose, so start each from a blank one.
    for name in (
        "RIDEDESK_ENV",
        "RIDEDESK_EMAIL_PROVIDER",
        "RIDEDESK_SMS_PROVIDER",
        "RIDEDESK_RESEND_API_KEY",
        "RIDEDESK_EMAIL_FROM",
        "RIDEDESK_TRUSTED_PROXY_HOPS",
        "RIDEDESK_PROXY_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)


JOB_SECRET = "a-long-random-job-secret-for-the-suite"  # noqa: S105  (a test value, not a secret)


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
    monkeypatch.setenv("RIDEDESK_JOB_SECRET", JOB_SECRET)
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "disabled")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")

    settings = Settings(_env_file=None)

    assert (settings.email_provider, settings.sms_provider) == ("disabled", "disabled")


def test_production_accepts_real_email_with_sms_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_JOB_SECRET", JOB_SECRET)
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")

    assert Settings(_env_file=None).sms_provider == "disabled"


def test_suite_settings_ignore_the_developers_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A developer with real keys in their shell must never send real mail from a test.
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("RIDEDESK_RESEND_API_KEY", "re_real_key")
    monkeypatch.setenv("RIDEDESK_EMAIL_FROM", "rides@example.com")
    monkeypatch.setenv("RIDEDESK_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("RIDEDESK_MAPS_PROVIDER", "google")

    settings = suite_settings()

    assert settings.env == "development"
    assert (
        settings.email_provider,
        settings.sms_provider,
        settings.llm_provider,
        settings.maps_provider,
        settings.payments_provider,
    ) == ("mock", "mock", "mock", "mock", "mock")
    assert isinstance(build_adapters(settings).email, MockEmail)


def test_production_needs_a_job_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "disabled")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")

    with pytest.raises(ValidationError, match="needs RIDEDESK_JOB_SECRET"):
        Settings(_env_file=None)

    monkeypatch.setenv("RIDEDESK_JOB_SECRET", "")
    with pytest.raises(ValidationError, match="needs RIDEDESK_JOB_SECRET"):
        Settings(_env_file=None)


def test_the_job_secret_is_kept_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_JOB_SECRET", JOB_SECRET)

    assert JOB_SECRET not in repr(Settings(_env_file=None))


def test_the_production_guards_compose(monkeypatch: pytest.MonkeyPatch) -> None:
    # Real or disabled messages, a live Stripe key and a job secret: all accepted together.
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")
    monkeypatch.setenv("RIDEDESK_PAYMENTS_PROVIDER", "stripe")
    monkeypatch.setenv("RIDEDESK_STRIPE_SECRET_KEY", "sk_live_not_a_real_key")
    monkeypatch.setenv("RIDEDESK_JOB_SECRET", JOB_SECRET)

    settings = Settings(_env_file=None)

    assert settings.job_secret is not None
    assert settings.payments_provider == "stripe"

    # Without the job secret, the same production setup refuses to start.
    monkeypatch.delenv("RIDEDESK_JOB_SECRET")
    with pytest.raises(ValidationError, match="needs RIDEDESK_JOB_SECRET"):
        Settings(_env_file=None)


def test_production_needs_a_job_secret_of_at_least_32_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "disabled")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")

    monkeypatch.setenv("RIDEDESK_JOB_SECRET", "x" * 31)
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(_env_file=None)

    monkeypatch.setenv("RIDEDESK_JOB_SECRET", "x" * 32)
    assert Settings(_env_file=None).job_secret is not None


def test_owner_origins_are_normalized() -> None:
    settings = suite_settings(
        owner_origins=["HTTPS://App.Example.com/", " https://ridedesk-web-123.us-central1.run.app "]
    )

    assert settings.owner_origins == [
        "https://app.example.com",
        "https://ridedesk-web-123.us-central1.run.app",
    ]


@pytest.mark.parametrize("bad", ["app.example.com", "https://app.example.com/login", "https://"])
def test_an_owner_origin_must_be_a_bare_origin(bad: str) -> None:
    with pytest.raises(ValidationError, match="RIDEDESK_OWNER_ORIGINS"):
        suite_settings(owner_origins=[bad])


def test_production_with_more_than_one_hop_needs_a_proxy_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RIDEDESK_ENV", "production")
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "disabled")
    monkeypatch.setenv("RIDEDESK_SMS_PROVIDER", "disabled")
    monkeypatch.setenv("RIDEDESK_JOB_SECRET", "x" * 32)
    monkeypatch.setenv("RIDEDESK_TRUSTED_PROXY_HOPS", "2")

    with pytest.raises(ValidationError, match="RIDEDESK_PROXY_SECRET"):
        Settings(_env_file=None)

    monkeypatch.setenv("RIDEDESK_PROXY_SECRET", "x" * 31)
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(_env_file=None)

    monkeypatch.setenv("RIDEDESK_PROXY_SECRET", "x" * 32)
    assert Settings(_env_file=None).trusted_proxy_hops == 2
