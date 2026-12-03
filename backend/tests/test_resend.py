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


def test_the_idempotency_key_is_sent_when_given() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "abc"})

    resend = resend_with(httpx.MockTransport(handler))
    resend.send(EmailMessage(to="a@example.com", subject="s", body="b", idempotency_key="m-1"))
    resend.send(EmailMessage(to="a@example.com", subject="s", body="b"))

    assert seen[0].headers["Idempotency-Key"] == "m-1"
    assert "Idempotency-Key" not in seen[1].headers


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={}),
        httpx.Response(200, json=["unexpected"]),
        httpx.Response(202, json={"id": ""}),
    ],
)
def test_an_accepted_email_with_an_unreadable_body_counts_as_sent(
    response: httpx.Response,
) -> None:
    # Resend took the email (2xx); losing its id must not mark the send failed.
    result = resend_with(httpx.MockTransport(lambda _: response)).send(
        EmailMessage(to="a@example.com", subject="s", body="b")
    )

    assert result.provider_message_id is None


def test_closing_resend_closes_its_http_client() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
    resend = ResendEmail("re_test_key", "rides@example.com", client)

    resend.close()

    assert client.is_closed
