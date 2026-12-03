"""Pick each external service's implementation from settings.

Each table is typed by its interface, so mypy rejects a provider whose methods
do not match. A real provider is one more entry, and the contract tests in
tests/contracts/ then run against it too.
"""

from collections.abc import Callable
from dataclasses import dataclass

import anthropic
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from ridedesk.adapters.calendar import CalendarProvider, DatabaseCalendar, MockCalendar
from ridedesk.adapters.llm import AnthropicLlm, LlmClient, MockLlm
from ridedesk.adapters.maps import GoogleMaps, MapsProvider, MockMaps
from ridedesk.adapters.messages import EmailSender, MockEmail, MockSms, SmsSender
from ridedesk.adapters.payments import MockPayments, PaymentProvider
from ridedesk.settings import Settings


class ProviderNotConfiguredError(RuntimeError):
    """A real provider whose settings (an API key, say) are missing.

    Contract tests skip a provider that raises this, so live providers only run
    when their keys are set.
    """


def google_maps(settings: Settings) -> GoogleMaps:
    key = settings.google_maps_api_key
    # An empty value (a placeholder copied from .env.example) counts as unset.
    if key is None or not key.get_secret_value():
        raise ProviderNotConfiguredError("set RIDEDESK_GOOGLE_MAPS_API_KEY")
    return GoogleMaps(key.get_secret_value())


MAPS: dict[str, Callable[[Settings], MapsProvider]] = {
    "mock": lambda _: MockMaps(),
    "google": google_maps,
}


def database_calendar(settings: Settings) -> DatabaseCalendar:
    # NullPool: no idle connections to manage or dispose of. One short
    # connection per availability check is plenty at this load.
    return DatabaseCalendar(create_engine(settings.database_url, poolclass=NullPool))


CALENDAR: dict[str, Callable[[Settings], CalendarProvider]] = {
    "mock": lambda _: MockCalendar(),
    "database": database_calendar,
}
EMAIL: dict[str, Callable[[Settings], EmailSender]] = {"mock": lambda _: MockEmail()}
SMS: dict[str, Callable[[Settings], SmsSender]] = {"mock": lambda _: MockSms()}
PAYMENTS: dict[str, Callable[[Settings], PaymentProvider]] = {"mock": lambda _: MockPayments()}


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
    return AnthropicLlm(client, settings.llm_model)


LLM: dict[str, Callable[[Settings], LlmClient]] = {
    "mock": lambda _: MockLlm(),
    "anthropic": anthropic_llm,
}


@dataclass(frozen=True)
class Adapters:
    maps: MapsProvider
    calendar: CalendarProvider
    email: EmailSender
    sms: SmsSender
    payments: PaymentProvider
    llm: LlmClient


def build_adapters(settings: Settings) -> Adapters:
    return Adapters(
        maps=MAPS[settings.maps_provider](settings),
        calendar=CALENDAR[settings.calendar_provider](settings),
        email=EMAIL[settings.email_provider](settings),
        sms=SMS[settings.sms_provider](settings),
        payments=PAYMENTS[settings.payments_provider](settings),
        llm=LLM[settings.llm_provider](settings),
    )
