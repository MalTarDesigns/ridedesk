"""Every registered implementation of an interface runs the same contract suite.

A real provider joins by adding itself to its table in the registry. One whose
settings are missing raises ProviderNotConfiguredError and is skipped, so live
providers only run when their keys are set. Providers are built with settings
pointed at the test database, for those that keep their data there. A
`disabled` channel sends nothing, so it is skipped too.
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from ridedesk.adapters import registry
from ridedesk.adapters.messages import Disabled
from ridedesk.settings import Settings
from tests.factories import suite_settings


def implementations(
    table: dict[str, Callable[[Settings], Any]],
    settings_for: dict[str, dict[str, Any]] | None = None,
) -> Any:
    """A fixture over every provider in table, built with any per-provider settings."""
    names = sorted(table)

    @pytest.fixture(params=names, ids=names)
    def build(request: pytest.FixtureRequest) -> Iterator[Any]:
        database_url = request.getfixturevalue("database_url")
        overrides = (settings_for or {}).get(request.param, {})
        try:
            provider = table[request.param](suite_settings(database_url=database_url, **overrides))
        except registry.ProviderNotConfiguredError as missing:
            pytest.skip(f"{request.param} is not configured: {missing}")
        if isinstance(provider, Disabled):
            pytest.skip(f"{request.param} refuses every send by design (tested in the registry)")
        yield provider
        if close := getattr(provider, "close", None):
            close()

    return build


maps = implementations(registry.MAPS)
calendar = implementations(registry.CALENDAR)
email = implementations(registry.EMAIL)
sms = implementations(registry.SMS)
payments = implementations(registry.PAYMENTS)
# The model each live provider runs the contract with. Gemini's is free tier.
CONTRACT_MODELS = {
    "anthropic": "anthropic:claude-sonnet-5-5",
    "google": "google:gemini-3.5-flash-lite",
    "openai": "openai:gpt-5-mini",
}
llm = implementations(
    registry.LLM, {name: {"llm_model": model} for name, model in CONTRACT_MODELS.items()}
)
