"""Email and SMS senders. Mocks keep an outbox so tests can read what was sent."""

import uuid
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field


class EmailMessage(BaseModel):
    to: str = Field(min_length=3)
    subject: str
    body: str
    reply_to: str | None = None
    # Lets a provider drop a repeat of the same send, for example after a retry.
    idempotency_key: str | None = None


class SmsMessage(BaseModel):
    to: str = Field(min_length=7)
    body: str = Field(min_length=1)


class SendResult(BaseModel):
    # None when the provider accepted the message but its reply had no readable id.
    provider_message_id: str | None


class EmailSender(Protocol):
    def send(self, message: EmailMessage) -> SendResult: ...


class SmsSender(Protocol):
    def send(self, message: SmsMessage) -> SendResult: ...


class MockEmail:
    def __init__(self) -> None:
        self.outbox: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> SendResult:
        self.outbox.append(message)
        return SendResult(provider_message_id=f"mock-email-{uuid.uuid4().hex}")


class MockSms:
    def __init__(self) -> None:
        self.outbox: list[SmsMessage] = []

    def send(self, message: SmsMessage) -> SendResult:
        self.outbox.append(message)
        return SendResult(provider_message_id=f"mock-sms-{uuid.uuid4().hex}")


class ChannelDisabledError(RuntimeError):
    """A send through a channel this deployment has turned off."""


class Disabled:
    """A channel turned off on purpose (`disabled` provider): every send is refused.

    Production can run without a real provider for a channel, for example before
    an SMS provider is chosen. The send service checks for this first and raises
    MessageError, and the dashboard can hide the channel.
    """

    channel: str

    def _refuse(self) -> SendResult:
        raise ChannelDisabledError(f"{self.channel} is turned off for this deployment")


class DisabledEmail(Disabled):
    channel = "email"

    def send(self, message: EmailMessage) -> SendResult:
        return self._refuse()


class DisabledSms(Disabled):
    channel = "sms"

    def send(self, message: SmsMessage) -> SendResult:
        return self._refuse()


class EmailSendError(RuntimeError):
    """The provider refused the email or could not be reached."""


class ResendEmail:
    """Sends through Resend's HTTP API (https://resend.com/docs/api-reference/emails/send-email)."""

    URL = "https://api.resend.com/emails"

    def __init__(self, api_key: str, sender: str, client: httpx.Client | None = None) -> None:
        self._api_key = api_key
        self._sender = sender
        self._client = client or httpx.Client(timeout=10)

    def close(self) -> None:
        self._client.close()

    def send(self, message: EmailMessage) -> SendResult:
        payload: dict[str, Any] = {
            "from": self._sender,
            "to": [message.to],
            "subject": message.subject,
            "text": message.body,
        }
        if message.reply_to:
            payload["reply_to"] = message.reply_to
        headers = {"Authorization": f"Bearer {self._api_key}"}
        if message.idempotency_key:
            headers["Idempotency-Key"] = message.idempotency_key
        try:
            response = self._client.post(self.URL, headers=headers, json=payload)
        except httpx.HTTPError as error:
            raise EmailSendError(f"Resend could not be reached: {type(error).__name__}") from error
        if response.is_error:
            raise EmailSendError(f"Resend answered {response.status_code}: {response.text[:500]}")
        # A 2xx means Resend took the email. An unreadable reply loses only its id.
        try:
            sent_id = response.json().get("id")
        except (ValueError, AttributeError):
            sent_id = None
        return SendResult(
            provider_message_id=sent_id if isinstance(sent_id, str) and sent_id else None
        )
