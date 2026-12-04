"""POST /v1/businesses/{id}/intake/parse, against the mock LLM only."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.llm import LlmError, MockLlm
from ridedesk.api.v1.intake import get_now
from ridedesk.models import AiCall
from tests.api_helpers import Api

SAMPLE = "Mr. Smith, JFK pickup Fri 9pm, 4 people plus golf bags, SUV, $180, paying Zelle"
# Thursday 12/03/2026, 21:30 in New York, and already Friday in UTC.
NOW = datetime(2026, 12, 4, 2, 30, tzinfo=UTC)

GOOD_REPLY = {
    "fields": [
        {"key": "name", "value": "Mr. Smith", "confidence": 0.9},
        {"key": "pickup", "value": "JFK", "confidence": 0.95},
        {"key": "pickup_at", "value": "2026-12-04T21:00", "confidence": 0.85},
        {"key": "passengers", "value": "4", "confidence": 0.95},
        {"key": "vehicle_class", "value": "suv", "confidence": 0.9},
        {"key": "notes", "value": "Golf bags", "confidence": 0.8},
    ],
    "unclear": [],
}


@pytest.fixture
def llm(api: Api) -> Iterator[MockLlm]:
    api.app.dependency_overrides[get_now] = lambda: NOW
    mock: MockLlm = api.app.state.adapters.llm
    yield mock
    api.app.dependency_overrides.clear()


def parse(api: Api, business_id: uuid.UUID, text: str = SAMPLE) -> Any:
    return api.client.post(f"/v1/businesses/{business_id}/intake/parse", json={"text": text})


def owned(api: Api) -> uuid.UUID:
    """A business with its owner logged in: parsing is the owner's."""
    business = api.business()
    api.log_in_as_owner(business)
    return business


def calls(api: Api, business_id: uuid.UUID) -> list[AiCall]:
    with Session(api.engine) as session:
        rows = session.scalars(
            select(AiCall).where(AiCall.business_id == business_id).order_by(AiCall.created_at)
        )
        return list(rows)


def test_parsing_needs_the_owner_to_be_logged_in(api: Api, llm: MockLlm) -> None:
    # Each parse is a paid model call, so only the owner may make one.
    business = api.business()

    response = parse(api, business)

    assert response.status_code == 401
    assert llm.calls == []
    assert calls(api, business) == []


def test_an_owner_cannot_parse_for_another_business(api: Api, llm: MockLlm) -> None:
    theirs = api.business()
    owned(api)

    response = parse(api, theirs)

    # 404, not 403, so another tenant's id is not confirmed to exist.
    assert response.status_code == 404
    assert llm.calls == []
    assert calls(api, theirs) == []


def test_the_owner_can_parse(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue(GOOD_REPLY)

    assert parse(api, business).status_code == 200
    assert len(llm.calls) == 1


def test_free_text_becomes_form_fields_with_confidence(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue(GOOD_REPLY)

    response = parse(api, business)

    assert response.status_code == 200
    body = response.json()
    assert body["fallback"] is False
    assert body["fields"]["passengers"] == {"value": 4, "confidence": 0.95}
    assert body["fields"]["vehicle_class"]["value"] == "suv"
    assert body["missing"] == ["email"]
    assert body["unclear"] == []
    assert "price" not in body["fields"]


def test_relative_dates_resolve_in_the_business_timezone(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue(GOOD_REPLY)

    body = parse(api, business).json()

    # The model was told it is Thursday evening in New York, not Friday in UTC,
    # so "Fri 9pm" is the next day, and the answer is read as New York time.
    _, user = llm.calls[-1]
    assert "Current local time: Thursday, 2026-12-03 21:30 (America/New_York)" in user
    assert body["fields"]["pickup_at"]["value"] == "2026-12-04T21:00:00-05:00"


def test_every_call_is_logged_with_input_output_tokens_latency_and_cost(
    api: Api, llm: MockLlm
) -> None:
    business = owned(api)
    llm.queue(GOOD_REPLY)

    parse(api, business)

    [call] = calls(api, business)
    assert call.purpose == "intake_parse"
    assert call.status == "ok"
    assert SAMPLE in call.input["user"]
    assert "pickup_at" in call.input["system"]
    assert call.output is not None and '"Mr. Smith"' in call.output
    assert call.input_tokens and call.output_tokens  # counted, so not None or 0
    assert call.latency_ms == 0
    assert call.cost_usd == 0
    assert calls(api, api.business()) == []  # scoped to its business


def test_bad_json_is_retried_once(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue("Sure! Here are the fields: {")
    llm.queue(GOOD_REPLY)

    body = parse(api, business).json()

    assert body["fallback"] is False
    assert body["fields"]["pickup"]["value"] == "JFK"
    assert [call.status for call in calls(api, business)] == ["invalid_output", "ok"]


def test_bad_json_twice_returns_an_empty_parse_with_fallback(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue("{not json")
    llm.queue({"fields": "pickup is JFK"})

    response = parse(api, business)

    assert response.status_code == 200
    assert response.json() == {
        "fields": {},
        "missing": ["name", "email", "pickup", "pickup_at", "passengers", "vehicle_class"],
        "unclear": [],
        "fallback": True,
    }
    logged = calls(api, business)
    assert [call.status for call in logged] == ["invalid_output", "invalid_output"]
    assert logged[0].output == "{not json"


def test_a_timeout_falls_back_without_a_retry(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue(LlmError("no answer", status="timeout", model="claude-sonnet-5-5", latency_ms=20000))

    response = parse(api, business)

    assert response.status_code == 200
    assert response.json()["fallback"] is True
    assert len(llm.calls) == 1
    [call] = calls(api, business)
    assert (call.status, call.output, call.latency_ms) == ("timeout", None, 20000)


def test_low_confidence_fields_are_flagged_unclear(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue(
        {
            "fields": [
                {"key": "pickup", "value": "the usual place", "confidence": 0.3},
                {"key": "passengers", "value": "4", "confidence": 0.9},
            ],
            "unclear": ["pickup_at"],
        }
    )

    body = parse(api, business, "pick me up at the usual place, 4 of us, sometime Friday").json()

    assert body["fields"]["pickup"] == {"value": "the usual place", "confidence": 0.3}
    assert body["unclear"] == ["pickup", "pickup_at"]
    assert body["missing"] == ["name", "email", "vehicle_class"]


def test_an_unknown_business_is_404(api: Api, llm: MockLlm) -> None:
    owned(api)

    assert parse(api, uuid.uuid4()).status_code == 404
    assert llm.calls == []


@pytest.mark.parametrize("text", ["", "x" * 2001])
def test_text_must_be_1_to_2000_characters(api: Api, llm: MockLlm, text: str) -> None:
    assert parse(api, owned(api), text).status_code == 422
    assert llm.calls == []


def test_the_endpoint_is_in_the_openapi_document(api: Api) -> None:
    paths = api.client.get("/v1/openapi.json").json()["paths"]

    assert "post" in paths["/v1/businesses/{business_id}/intake/parse"]


def test_a_cut_off_reply_falls_back_without_a_retry(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue(
        LlmError(
            "cut off",
            status="truncated",
            model="mock",
            raw='{"fields": [',
            input_tokens=9,
            output_tokens=8000,
        )
    )

    body = parse(api, business).json()

    assert body["fallback"] is True
    assert len(llm.calls) == 1
    assert [call.status for call in calls(api, business)] == ["truncated"]


def test_a_non_finite_confidence_is_invalid_output_and_retried(api: Api, llm: MockLlm) -> None:
    business = owned(api)
    llm.queue('{"fields": [{"key": "pickup", "value": "JFK", "confidence": NaN}], "unclear": []}')
    llm.queue(GOOD_REPLY)

    body = parse(api, business).json()

    assert body["fallback"] is False
    assert [call.status for call in calls(api, business)] == ["invalid_output", "ok"]


def test_calls_are_kept_when_the_request_fails_after_them(
    api: Api, llm: MockLlm, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> None:
        raise RuntimeError("a bug after the model call")

    monkeypatch.setattr("ridedesk.intake.to_form", broken)
    business = owned(api)
    llm.queue(GOOD_REPLY)

    with pytest.raises(RuntimeError):
        parse(api, business)

    assert [call.status for call in calls(api, business)] == ["ok"]


def test_a_parse_from_another_site_is_refused(api: Api, llm: MockLlm) -> None:
    business = owned(api)

    response = api.client.post(
        f"/v1/businesses/{business}/intake/parse",
        json={"text": SAMPLE},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert llm.calls == []
