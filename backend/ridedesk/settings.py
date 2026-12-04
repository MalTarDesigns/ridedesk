from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from RIDEDESK_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="RIDEDESK_", env_file=".env", extra="ignore")

    # The default matches the local Docker Compose database. Every other
    # environment sets RIDEDESK_DATABASE_URL.
    database_url: str = "postgresql+psycopg://ridedesk:ridedesk@localhost:5432/ridedesk"

    # Send the owner's session cookie over HTTPS only. Chrome and Firefox treat
    # http://localhost as secure and keep the cookie, so local development works
    # with this on. Safari may drop it on plain http, so set
    # RIDEDESK_SESSION_COOKIE_SECURE=false for local Safari, or to test from
    # another device over plain HTTP on a LAN. Never turn it off in production.
    session_cookie_secure: bool = True

    # Folder holding verticals/<vertical>.yaml default configs.
    verticals_dir: Path = Path(__file__).resolve().parent.parent / "verticals"

    # Which implementation backs each external service. "mock" needs no keys.
    # "google" prices by real driving distance and needs google_maps_api_key.
    maps_provider: Literal["mock", "google"] = "mock"
    # "database" reads availability from the bookings table, so it survives a
    # restart. "mock" keeps events in memory, for tests.
    calendar_provider: Literal["mock", "database"] = "database"
    email_provider: Literal["mock"] = "mock"
    sms_provider: Literal["mock"] = "mock"
    payments_provider: Literal["mock"] = "mock"
    llm_provider: Literal["mock", "anthropic"] = "mock"

    # The Anthropic provider. The key is only needed when llm_provider is "anthropic".
    anthropic_api_key: SecretStr | None = None
    llm_model: str = "claude-sonnet-5-5"
    llm_timeout_seconds: float = 20.0

    # Google Maps Platform key with the Routes API enabled.
    google_maps_api_key: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
