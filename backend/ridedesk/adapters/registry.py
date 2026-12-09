"""Pick each external service's implementation from settings.

Each table is typed by its interface, so mypy rejects a provider whose methods
do not match. A real provider is one more entry, and the contract tests in
tests/contracts/ then run against it too.
"""

from collections.abc import Callable
from dataclasses import dataclass

import anthropic
import openai
import stripe
from google import genai
from sqlalchemy import create_engine

from ridedesk.adapters.calendar import CalendarProvider, DatabaseCalendar, MockCalendar
from ridedesk.adapters.llm import AnthropicLlm, LlmClient, MockLlm
from ridedesk.adapters.llm_google import GeminiLlm, gemini_http_options
from ridedesk.adapters.llm_openai import OPENAI_BASE_URL, OpenAiLlm
from ridedesk.adapters.maps import CachedMaps, GoogleMaps, MapsProvider, MockMaps
from ridedesk.adapters.messages import (
    DisabledEmail,
    DisabledSms,
    EmailSender,
    MockEmail,
    MockSms,
    ResendEmail,
    SmsSender,
)
from ridedesk.adapters.payments import MockPayments, PaymentProvider, StripePayments
from ridedesk.settings import Settings


class ProviderNotConfiguredError(RuntimeError):
    """A real provider whose settings (an API key, say) are missing.

    Contract tests skip a provider that raises this, so live providers only run
    when their keys are set.
    """


def google_maps(settings: Settings) -> CachedMaps:
    key = settings.google_maps_api_key
    # An empty value (a placeholder copied from .env.example) counts as unset.
    if key is None or not key.get_secret_value():
        raise ProviderNotConfiguredError("set RIDEDESK_GOOGLE_MAPS_API_KEY")
    return CachedMaps(GoogleMaps(key.get_secret_value()), max_entries=512, ttl_seconds=3600)


MAPS: dict[str, Callable[[Settings], MapsProvider]] = {
    "mock": lambda _: MockMaps(),
    "google": google_maps,
}


def database_calendar(settings: Settings) -> DatabaseCalendar:
    # A small pool of its own, closed with the app (Adapters.close).
    engine = create_engine(
        settings.database_url,
        pool_size=2,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )
    return DatabaseCalendar(engine)


CALENDAR: dict[str, Callable[[Settings], CalendarProvider]] = {
    "mock": lambda _: MockCalendar(),
    "database": database_calendar,
}


def _resend(settings: Settings) -> EmailSender:
    # An empty value (a copied .env.example) counts as missing.
    key = settings.resend_api_key.get_secret_value() if settings.resend_api_key else ""
    if not key or not settings.email_from:
        raise ProviderNotConfiguredError("set RIDEDESK_RESEND_API_KEY and RIDEDESK_EMAIL_FROM")
    return ResendEmail(key, settings.email_from)


EMAIL: dict[str, Callable[[Settings], EmailSender]] = {
    "mock": lambda _: MockEmail(),
    "disabled": lambda _: DisabledEmail(),
    "resend": _resend,
}
SMS: dict[str, Callable[[Settings], SmsSender]] = {
    "mock": lambda _: MockSms(),
    "disabled": lambda _: DisabledSms(),
}


STRIPE_TIMEOUT_SECONDS = 10
STRIPE_RETRIES = 2


def stripe_payments(settings: Settings) -> StripePayments:
    # An empty value (a copied .env.example) counts as unset.
    key = settings.stripe_secret_key.get_secret_value() if settings.stripe_secret_key else ""
    if not key:
        raise ProviderNotConfiguredError("set RIDEDESK_STRIPE_SECRET_KEY")
    return StripePayments(
        stripe.StripeClient(
            key,
            # A confirmation waits on this call, so it fails fast and the
            # message goes without its card line rather than hanging. The SDK
            # retries network errors with an idempotency key, so a retry never
            # makes a second link.
            http_client=stripe.RequestsClient(timeout=STRIPE_TIMEOUT_SECONDS),
            max_network_retries=STRIPE_RETRIES,
        )
    )


PAYMENTS: dict[str, Callable[[Settings], PaymentProvider]] = {
    "mock": lambda _: MockPayments(),
    "stripe": stripe_payments,
}


def anthropic_llm(settings: Settings) -> AnthropicLlm:
    # An empty value (a copied .env.example) counts as unset.
    if not settings.anthropic_api_key or not settings.anthropic_api_key.get_secret_value():
        raise ProviderNotConfiguredError("set RIDEDESK_ANTHROPIC_API_KEY")
    client = anthropic.Anthropic(
        api_key=settings.anthropic_api_key.get_secret_value(),
        timeout=settings.llm_timeout_seconds,
        # No SDK retries: the caller decides what to retry, and each attempt is
        # its own ai_calls row, so one row is one HTTP request.
        max_retries=0,
    )
    return AnthropicLlm(client, settings.llm_model_name)


def google_llm(settings: Settings) -> GeminiLlm:
    # An empty value (a copied .env.example) counts as unset.
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
    if not key:
        raise ProviderNotConfiguredError("set RIDEDESK_GEMINI_API_KEY")
    client = genai.Client(
        api_key=key,
        # The Gemini API, never Vertex AI, whatever GOOGLE_* variables are set.
        vertexai=False,
        # No retries, the timeout in milliseconds, and Google's own address, so a
        # stray GOOGLE_GEMINI_BASE_URL cannot send the key and prompts elsewhere.
        http_options=gemini_http_options(settings.llm_timeout_seconds),
    )
    return GeminiLlm(client, settings.llm_model_name)


def openai_llm(settings: Settings) -> OpenAiLlm:
    # An empty value (a copied .env.example) counts as unset.
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else ""
    if not key:
        raise ProviderNotConfiguredError("set RIDEDESK_OPENAI_API_KEY")
    # No SDK retries, as for Anthropic: each attempt is its own ai_calls row.
    client = openai.OpenAI(
        api_key=key,
        # OpenAI's own address, so a stray OPENAI_BASE_URL cannot send the key elsewhere.
        base_url=OPENAI_BASE_URL,
        timeout=settings.llm_timeout_seconds,
        max_retries=0,
    )
    return OpenAiLlm(client, settings.llm_model_name)


LLM: dict[str, Callable[[Settings], LlmClient]] = {
    "mock": lambda _: MockLlm(),
    "anthropic": anthropic_llm,
    "google": google_llm,
    "openai": openai_llm,
}


@dataclass(frozen=True)
class Adapters:
    maps: MapsProvider
    calendar: CalendarProvider
    email: EmailSender
    sms: SmsSender
    payments: PaymentProvider
    llm: LlmClient

    def close(self) -> None:
        """Release what the providers hold open (connection pools, HTTP clients)."""
        for adapter in (self.maps, self.calendar, self.email, self.sms, self.payments, self.llm):
            close = getattr(adapter, "close", None)
            if close is not None:
                close()


def build_adapters(settings: Settings) -> Adapters:
    return Adapters(
        maps=MAPS[settings.maps_provider](settings),
        calendar=CALENDAR[settings.calendar_provider](settings),
        email=EMAIL[settings.email_provider](settings),
        sms=SMS[settings.sms_provider](settings),
        payments=PAYMENTS[settings.payments_provider](settings),
        llm=LLM[settings.llm_provider](settings),
    )
