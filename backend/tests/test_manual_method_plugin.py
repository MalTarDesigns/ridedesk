"""A new manual method needs only an adapter and config (S-12.AC-4).

The adapter is a real module file, written to a temporary folder that is
added to the `ridedesk.adapters.manual` package path, the same as dropping a
file into the package. Nothing registers it by hand: the package finds and
imports it. The config entry is an override. If the package stopped loading
its modules, the confirmation would fall back to the standard wording and
these tests would fail.
"""

import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from textwrap import dedent

import pytest
from sqlalchemy.orm import Session

import ridedesk
from ridedesk.adapters import manual
from ridedesk.adapters.manual import StandardManualMethod, manual_method
from ridedesk.adapters.registry import Adapters
from ridedesk.config.loader import resolve_config
from ridedesk.messages import send_booking_confirmation
from ridedesk.models import Booking, Business
from tests.api_helpers import Api
from tests.test_bookings_api import book

KEY = "fake_wallet"
MODULE = "fake_wallet_adapter"
ADAPTER = dedent(
    """
    from ridedesk.adapters.manual import PaymentDue
    from ridedesk.config.schema import PaymentMethod


    class FakeWallet:
        \"\"\"A made-up wallet app whose customers pay to a code, not a handle.\"\"\"

        def instructions(self, method: PaymentMethod, due: PaymentDue) -> str:
            return f"{method.display_name}: open the app and pay code W-{due.reference}."


    METHODS = {"fake_wallet": FakeWallet()}
    """
)
FAKE_METHOD = {
    "key": KEY,
    "kind": "manual",
    "display_name": "Fake Wallet",
    "instructions": "Not used: the adapter words this method.",
    "enabled": True,
}
CONFIRMATION = {
    "subject": "Booked",
    "body": "Ride {booking_number}.\n\n{payment_instructions}",
}


@pytest.fixture
def plugin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The adapter module, in a folder on the package's path."""
    (tmp_path / f"{MODULE}.py").write_text(ADAPTER)
    monkeypatch.setattr(manual, "__path__", [*manual.__path__, str(tmp_path)])
    manual.registered.cache_clear()
    yield tmp_path
    manual.registered.cache_clear()
    sys.modules.pop(f"{manual.__name__}.{MODULE}", None)


@pytest.mark.usefixtures("plugin_dir")
def test_the_package_loads_the_dropped_in_module() -> None:
    adapter = manual_method(KEY)

    assert type(adapter).__name__ == "FakeWallet"
    assert isinstance(manual_method("zelle"), StandardManualMethod)


def test_without_the_module_the_method_falls_back_to_the_standard_wording() -> None:
    manual.registered.cache_clear()

    assert isinstance(manual_method(KEY), StandardManualMethod)


def business_with_fake_method(api: Api) -> uuid.UUID:
    return api.business(
        overrides={"payment_methods": [FAKE_METHOD], "templates": {"confirmation": CONFIRMATION}}
    )


@pytest.mark.usefixtures("plugin_dir")
def test_the_confirmation_words_the_new_method_through_its_adapter(api: Api) -> None:
    business_id = business_with_fake_method(api)
    booking_id = uuid.UUID(api.requested_id(business_id, book(api, business_id)))
    adapters: Adapters = api.app.state.adapters

    with Session(api.engine) as session:
        booking = session.get_one(Booking, booking_id)
        business = session.get_one(Business, business_id)
        config = resolve_config(session, business, api.verticals_dir)
        message = send_booking_confirmation(session, adapters, config, booking)
        status, body = message.status, message.body

    number = booking_id.hex[:8].upper()
    assert status == "sent"
    assert body.splitlines() == [
        f"Ride {number}.",
        "",
        f"Payment reference: {number} (put it in the memo or note)",
        f"Fake Wallet: open the app and pay code W-{number}.",
    ]


@pytest.mark.usefixtures("plugin_dir")
def test_the_owner_marks_the_new_method_paid(api: Api) -> None:
    business_id = business_with_fake_method(api)
    booking_id = api.requested_id(business_id, book(api, business_id))
    api.log_in_as_owner(business_id)
    url = f"/v1/businesses/{business_id}/bookings/{booking_id}/payments"

    response = api.client.post(
        url, json={"method": KEY, "amount": "144.00", "idempotency_key": str(uuid.uuid4())}
    )

    assert response.status_code == 201
    summary = response.json()
    assert summary["status"] == "paid_in_full"
    assert summary["payments"][0]["method_name"] == "Fake Wallet"
    assert [m["key"] for m in summary["methods"]] == [KEY]


def test_the_new_method_touches_no_core_module(plugin_dir: Path) -> None:
    core = Path(ridedesk.__file__).parent
    modules = [core / "payments.py", core / "messages.py", *(core / "api").rglob("*.py")]

    assert all(path.is_file() for path in modules[:2])
    assert [path for path in modules if KEY in path.read_text()] == []
    # The adapter lives outside the installed package, in the test's own folder.
    assert not (plugin_dir / f"{MODULE}.py").resolve().is_relative_to(core)
