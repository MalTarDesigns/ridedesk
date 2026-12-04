"""The Stripe adapter's request, checked against a fake client (S-13.AC-1, AC-4).

No test here calls Stripe: the fake records what the adapter would have sent.
The live run is the contract suite, which skips without a key.
"""

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
import stripe as stripe_sdk
from pydantic import SecretStr

from ridedesk.adapters import registry
from ridedesk.adapters.payments import StripePayments
from tests.factories import suite_settings


class FakePaymentLinks:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.updated: list[tuple[str, dict[str, Any]]] = []

    def update(self, payment_link: str, params: dict[str, Any]) -> None:
        self.updated.append((payment_link, params))

    def create(self, params: dict[str, Any]) -> SimpleNamespace:
        self.sent.append(params)
        number = len(self.sent)
        return SimpleNamespace(
            id=f"plink_test_{number}", url=f"https://buy.stripe.com/test_{number}"
        )


def fake_stripe() -> tuple[StripePayments, FakePaymentLinks]:
    links = FakePaymentLinks()
    client: Any = SimpleNamespace(v1=SimpleNamespace(payment_links=links))
    return StripePayments(client), links


def test_a_link_is_one_card_payment_of_the_amount_in_cents() -> None:
    stripe, links = fake_stripe()

    link = stripe.create_link(
        Decimal("36.50"), "USD", "AB12CD34", metadata={"booking_id": "b-1", "business_id": "x-1"}
    )

    assert link.provider_reference == "plink_test_1"
    assert str(link.url) == "https://buy.stripe.com/test_1"
    assert (link.amount, link.currency, link.reference) == (Decimal("36.50"), "USD", "AB12CD34")
    assert links.sent == [
        {
            "line_items": [
                {
                    "price_data": {
                        "currency": "usd",
                        "unit_amount": 3650,
                        "product_data": {"name": "Booking AB12CD34"},
                    },
                    "quantity": 1,
                }
            ],
            "payment_method_types": ["card"],
            "restrictions": {"completed_sessions": {"limit": 1}},
            "metadata": {"booking_id": "b-1", "business_id": "x-1", "reference": "AB12CD34"},
        }
    ]


@pytest.mark.parametrize("amount", [Decimal(0), Decimal("-5")])
def test_a_non_positive_amount_never_reaches_stripe(amount: Decimal) -> None:
    stripe, links = fake_stripe()

    with pytest.raises(ValueError):
        stripe.create_link(amount, "USD", "AB12CD34")
    assert links.sent == []


@pytest.mark.parametrize("amount", ["10.005", "Infinity"])
def test_an_amount_that_is_not_whole_cents_is_refused(amount: str) -> None:
    stripe, links = fake_stripe()

    with pytest.raises(ValueError):
        stripe.create_link(Decimal(amount), "USD", "AB12CD34")
    assert links.sent == []


@pytest.mark.parametrize("key", [None, ""])
def test_the_stripe_provider_needs_a_secret_key(key: str | None) -> None:
    settings = suite_settings(
        payments_provider="stripe", stripe_secret_key=None if key is None else SecretStr(key)
    )

    with pytest.raises(registry.ProviderNotConfiguredError, match="RIDEDESK_STRIPE_SECRET_KEY"):
        registry.PAYMENTS["stripe"](settings)


def test_the_stripe_provider_builds_with_a_key() -> None:
    settings = suite_settings(payments_provider="stripe", stripe_secret_key=SecretStr("sk_test_x"))

    assert isinstance(registry.PAYMENTS["stripe"](settings), StripePayments)


@pytest.mark.parametrize("key", ["sk_live_x", "rk_live_x"])
def test_a_live_key_is_refused_outside_production(key: str) -> None:
    with pytest.raises(ValueError, match="live key"):
        suite_settings(stripe_secret_key=SecretStr(key))

    production = suite_settings(
        env="production",
        email_provider="disabled",
        sms_provider="disabled",
        stripe_secret_key=SecretStr(key),
        # Production also needs the scheduled jobs' secret (S-14).
        job_secret=SecretStr("a-long-random-job-secret-for-the-suite"),
    )
    assert production.stripe_secret_key is not None


@pytest.mark.parametrize("currency", ["JPY", "KRW", "BHD", "KWD"])
def test_a_currency_without_two_decimals_is_refused_before_stripe(currency: str) -> None:
    stripe, links = fake_stripe()

    with pytest.raises(ValueError, match=f"{currency} is not a two-decimal currency"):
        stripe.create_link(Decimal("100.00"), currency, "AB12CD34")
    assert links.sent == []


def test_the_stripe_client_times_out_after_ten_seconds_and_retries_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: dict[str, Any] = {}

    def client(key: str, **options: Any) -> SimpleNamespace:
        built.update(options, key=key)
        return SimpleNamespace()

    monkeypatch.setattr(stripe_sdk, "StripeClient", client)

    registry.PAYMENTS["stripe"](
        suite_settings(payments_provider="stripe", stripe_secret_key=SecretStr("sk_test_x"))
    )

    assert built["key"] == "sk_test_x"
    assert built["max_network_retries"] == 2
    assert built["http_client"]._timeout == 10


def test_deactivating_a_link_sets_it_inactive_at_stripe() -> None:
    stripe, links = fake_stripe()

    stripe.deactivate_link("plink_test_1")

    assert links.updated == [("plink_test_1", {"active": False})]
