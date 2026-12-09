from functools import lru_cache
from pathlib import Path
from typing import Literal, Self, get_args
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Which model provider backs the AI features. "mock" needs no key.
LlmProvider = Literal["mock", "anthropic", "google", "openai"]

# A shared secret short enough to guess is no guard. `openssl rand -hex 32` gives 64.
MIN_JOB_SECRET_LENGTH = 32


class Settings(BaseSettings):
    """Runtime settings, read from RIDEDESK_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="RIDEDESK_", env_file=".env", extra="ignore")

    # Production refuses mock email and SMS, so real customers never get a
    # confirmation that silently went nowhere. "disabled" is accepted: it turns
    # the channel off openly, and every send through it is refused.
    env: Literal["development", "production"] = "development"

    # The default matches the local Docker Compose database. Every other
    # environment sets RIDEDESK_DATABASE_URL.
    database_url: str = "postgresql+psycopg://ridedesk:ridedesk@localhost:5432/ridedesk"

    # Send the owner's session cookie over HTTPS only. Chrome and Firefox treat
    # http://localhost as secure and keep the cookie, so local development works
    # with this on. Safari may drop it on plain http, so set
    # RIDEDESK_SESSION_COOKIE_SECURE=false for local Safari, or to test from
    # another device over plain HTTP on a LAN. Never turn it off in production.
    session_cookie_secure: bool = True

    # Proxies in front of the app that each append to X-Forwarded-For. 0 uses
    # the socket peer (local development). Cloud Run's front end is one; nginx
    # on the web service forwarding the header adds a second. See docs/deploy.md.
    trusted_proxy_hops: int = Field(default=0, ge=0)

    # Shared secret nginx sends in X-RideDesk-Proxy. When set, only requests
    # carrying it are trusted for every hop above; anything else (a direct call
    # to the API's run.app URL) is trusted for Cloud Run's front end only.
    proxy_secret: SecretStr | None = None

    # Origins the dashboard is served from when that is not the API's own host,
    # because a reverse proxy sits between them (nginx on the web service in
    # production). Owner writes from these origins pass the same-origin check.
    # Stored normalized: lowercase scheme and host, no trailing slash.
    owner_origins: list[str] = []

    # Origins allowed to call the widget's public routes for every business, on
    # top of each business's own `widget.allowed_origins`. Empty unless set:
    # development sets the local widget test pages (see .env.example).
    cors_dev_origins: list[str] = []

    # Folder holding verticals/<vertical>.yaml default configs.
    verticals_dir: Path = Path(__file__).resolve().parent.parent / "verticals"

    # Which implementation backs each external service. "mock" needs no keys.
    # "google" prices by real driving distance and needs google_maps_api_key.
    maps_provider: Literal["mock", "google"] = "mock"
    # "database" reads availability from the bookings table, so it survives a
    # restart. "mock" keeps events in memory, for tests.
    calendar_provider: Literal["mock", "database"] = "database"
    email_provider: Literal["mock", "disabled", "resend"] = "mock"
    sms_provider: Literal["mock", "disabled"] = "mock"
    # "stripe" creates real Stripe Payment Links and needs stripe_secret_key.
    payments_provider: Literal["mock", "stripe"] = "mock"
    llm_provider: LlmProvider = "mock"

    # The model, as "<provider>:<model>", for example "anthropic:claude-sonnet-5-5"
    # or "google:gemini-3.5-flash-lite". The prefix must match llm_provider. A bare
    # name is accepted for anthropic only, as older configs set it. Adapters read
    # the bare name from llm_model_name.
    llm_model: str = "claude-sonnet-5-5"
    llm_timeout_seconds: float = 20.0

    # One key per provider, needed only when llm_provider names it.
    anthropic_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    # Google Maps Platform key with the Routes API enabled.
    google_maps_api_key: SecretStr | None = None

    # Resend, when RIDEDESK_EMAIL_PROVIDER=resend. The sender's domain must be
    # verified in Resend, for example "Example Rides <bookings@example.com>".
    resend_api_key: SecretStr | None = None
    email_from: str | None = None

    # Stripe, when RIDEDESK_PAYMENTS_PROVIDER=stripe: a secret key (sk_test_...
    # in test mode) to create links, and the webhook endpoint's signing secret
    # (whsec_...) to verify the events Stripe sends to /v1/webhooks/stripe.
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None

    # Shared secret that scheduled jobs (Cloud Scheduler) send in the
    # X-RideDesk-Job-Secret header. Unset, the job endpoints refuse every call.
    job_secret: SecretStr | None = None

    @field_validator("owner_origins")
    @classmethod
    def _normalize_owner_origins(cls, origins: list[str]) -> list[str]:
        normalized = []
        for origin in origins:
            value = normalize_origin(origin)
            if value is None:
                raise ValueError(
                    f"RIDEDESK_OWNER_ORIGINS: {origin!r} is not an origin like https://app.example.com"
                )
            normalized.append(value)
        return normalized

    @model_validator(mode="after")
    def _llm_model_matches_the_provider(self) -> Self:
        prefix, colon, bare = self.llm_model.partition(":")
        if not colon:
            # No prefix: the older form, which always meant Claude.
            if self.llm_provider not in ("mock", "anthropic"):
                raise ValueError(
                    f"RIDEDESK_LLM_PROVIDER={self.llm_provider} needs "
                    f"RIDEDESK_LLM_MODEL={self.llm_provider}:<model>"
                )
            return self
        known = [name for name in get_args(LlmProvider) if name != "mock"]
        if prefix not in known:
            hint = (
                f" (RIDEDESK_LLM_PROVIDER={self.llm_provider} needs "
                f"RIDEDESK_LLM_MODEL={self.llm_provider}:<model>)"
                if self.llm_provider != "mock"
                else ""
            )
            raise ValueError(
                f"RIDEDESK_LLM_MODEL: unknown provider {prefix!r}, "
                f"use one of {', '.join(known)}{hint}"
            )
        if self.llm_provider != "mock" and prefix != self.llm_provider:
            raise ValueError(
                f"RIDEDESK_LLM_PROVIDER={self.llm_provider} needs "
                f"RIDEDESK_LLM_MODEL={self.llm_provider}:<model>, not {self.llm_model!r}"
            )
        if not bare:
            raise ValueError(f"RIDEDESK_LLM_MODEL={self.llm_model!r} names no model")
        # Only checked, never rewritten, so the same values always validate again.
        return self

    @property
    def llm_model_name(self) -> str:
        """The model name without its provider prefix, as the provider's API expects it."""
        prefix, colon, bare = self.llm_model.partition(":")
        known = [name for name in get_args(LlmProvider) if name != "mock"]
        return bare if colon and prefix in known else self.llm_model

    @model_validator(mode="after")
    def _production_proxy_hops_need_a_secret(self) -> Self:
        # Without it, a direct call could claim to have come through nginx.
        secret = self.proxy_secret.get_secret_value() if self.proxy_secret else ""
        behind_nginx = self.env == "production" and self.trusted_proxy_hops > 1
        if behind_nginx and len(secret) < MIN_JOB_SECRET_LENGTH:
            raise ValueError(
                "RIDEDESK_TRUSTED_PROXY_HOPS above 1 needs RIDEDESK_PROXY_SECRET of at least "
                f"{MIN_JOB_SECRET_LENGTH} characters"
            )
        return self

    @model_validator(mode="after")
    def _no_mock_messages_in_production(self) -> Self:
        if self.env == "production":
            mocks = [
                f"RIDEDESK_{name.upper()}"
                for name in ("email_provider", "sms_provider")
                if getattr(self, name) == "mock"
            ]
            if mocks:
                raise ValueError(
                    f"RIDEDESK_ENV=production refuses mock providers: {', '.join(mocks)}"
                )
        return self

    @model_validator(mode="after")
    def _production_needs_a_job_secret(self) -> Self:
        # Without it the scheduled jobs (reminders) never run, and nothing says so.
        secret = self.job_secret.get_secret_value() if self.job_secret else ""
        if self.env == "production":
            if not secret:
                raise ValueError("RIDEDESK_ENV=production needs RIDEDESK_JOB_SECRET")
            if len(secret) < MIN_JOB_SECRET_LENGTH:
                raise ValueError(
                    f"RIDEDESK_JOB_SECRET must be at least {MIN_JOB_SECRET_LENGTH} characters"
                )
        return self

    @model_validator(mode="after")
    def _stripe_live_keys_only_in_production(self) -> Self:
        # A live key outside production would charge real cards from a laptop.
        key = self.stripe_secret_key.get_secret_value() if self.stripe_secret_key else ""
        if self.env != "production" and key.startswith(("sk_live_", "rk_live_")):
            raise ValueError("RIDEDESK_STRIPE_SECRET_KEY is a live key: use a test key (sk_test_)")
        return self


def normalize_origin(value: str) -> str | None:
    """`scheme://host[:port]` in lowercase, or None when value is not a bare origin."""
    parts = urlsplit(value.strip())
    if not parts.scheme or not parts.netloc or parts.path not in ("", "/"):
        return None
    if parts.query or parts.fragment:
        return None
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
