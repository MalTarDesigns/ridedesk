"""The Resend adapter's requests, checked against a fake transport. No key, no network."""

import json

import httpx
import pytest

from ridedesk.adapters import registry
from ridedesk.adapters.messages import EmailMessage, EmailSendError, ResendEmail
from ridedesk.settings import Settings


def resend_with(handler: httpx.MockTransport) -> ResendEmail:
    return ResendEmail("re_test_key", "Rides <rides@example.com>", httpx.Client(transport=handler))


def test_an_email_is_posted_to_resend_and_its_id_returned() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794"})

    result = resend_with(httpx.MockTransport(handler)).send(
        EmailMessage(to="ana@example.com", subject="Booked", body="See you.", reply_to="o@x.com")
    )

    assert result.provider_message_id == "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794"
    [request] = seen
    assert (request.method, str(request.url)) == ("POST", "https://api.resend.com/emails")
    assert request.headers["Authorization"] == "Bearer re_test_key"
    assert json.loads(request.content) == {
        "from": "Rides <rides@example.com>",
        "to": ["ana@example.com"],
        "subject": "Booked",
        "text": "See you.",
        "reply_to": "o@x.com",
    }


def test_reply_to_is_left_out_when_not_set() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "abc"})

    resend_with(httpx.MockTransport(handler)).send(
        EmailMessage(to="ana@example.com", subject="Booked", body="See you.")
    )

    assert "reply_to" not in json.loads(seen[0].content)


def test_a_refused_email_raises_with_the_status_and_reason() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"name": "validation_error", "message": "Invalid `to`"})

    with pytest.raises(EmailSendError, match=r"Resend answered 422: .*Invalid `to`"):
        resend_with(httpx.MockTransport(handler)).send(
            EmailMessage(to="nope@example.com", subject="Booked", body="See you.")
        )


def test_the_key_never_appears_in_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "API key is invalid"})

    with pytest.raises(EmailSendError) as caught:
        resend_with(httpx.MockTransport(handler)).send(
            EmailMessage(to="ana@example.com", subject="Booked", body="See you.")
        )

    assert "re_test_key" not in str(caught.value)


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"RIDEDESK_RESEND_API_KEY": "re_x"},
        {"RIDEDESK_EMAIL_FROM": "rides@example.com"},
        {"RIDEDESK_RESEND_API_KEY": "", "RIDEDESK_EMAIL_FROM": "rides@example.com"},
    ],
)
def test_resend_needs_both_a_key_and_a_sender(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    monkeypatch.delenv("RIDEDESK_RESEND_API_KEY", raising=False)
    monkeypatch.delenv("RIDEDESK_EMAIL_FROM", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(registry.ProviderNotConfiguredError, match="RIDEDESK_RESEND_API_KEY"):
        registry.EMAIL["resend"](Settings(_env_file=None))


def test_resend_is_built_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEDESK_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("RIDEDESK_RESEND_API_KEY", "re_x")
    monkeypatch.setenv("RIDEDESK_EMAIL_FROM", "rides@example.com")

    adapters = registry.build_adapters(Settings(_env_file=None))

    assert isinstance(adapters.email, ResendEmail)
