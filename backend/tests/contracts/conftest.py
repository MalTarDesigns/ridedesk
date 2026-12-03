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


def implementations(table: dict[str, Callable[[Settings], Any]]) -> Any:
    names = sorted(table)

    @pytest.fixture(params=names, ids=names)
    def build(request: pytest.FixtureRequest) -> Iterator[Any]:
        database_url = request.getfixturevalue("database_url")
        try:
            provider = table[request.param](suite_settings(database_url=database_url))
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
llm = implementations(registry.LLM)
