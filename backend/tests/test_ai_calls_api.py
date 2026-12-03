"""The owner's AI call log: list and detail (S-17.AC-4)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from ridedesk.models import AiCall
from tests.api_helpers import Api

START = datetime(2026, 12, 3, 15, tzinfo=UTC)


def add_call(api: Api, business_id: uuid.UUID, minutes: int, **values: Any) -> uuid.UUID:
    """One logged call, `minutes` after START, so the order is known."""
    row: dict[str, Any] = {
        "purpose": "intake_parse",
        "model": "claude-sonnet-5-5",
        "status": "ok",
        "input": {"system": "Read the request.", "user": "<request>Ada, 917-555-0134</request>"},
        "output": '{"fields": []}',
        "input_tokens": 1200,
        "output_tokens": 80,
        "latency_ms": 900,
        "cost_usd": Decimal("0.003200"),
    } | values
    with Session(api.engine) as session:
        call = AiCall(business_id=business_id, created_at=START + timedelta(minutes=minutes), **row)
        session.add(call)
        session.commit()
        return call.id


def owner(api: Api) -> uuid.UUID:
    business_id = api.business()
    api.log_in_as_owner(business_id)
    return business_id


def calls_url(business_id: uuid.UUID) -> str:
    return f"/v1/businesses/{business_id}/ai-calls"


def test_the_log_needs_the_owner(api: Api) -> None:
    business_id = api.business()
    call_id = add_call(api, business_id, 0)

    assert api.client.get(calls_url(business_id)).status_code == 401
    assert api.client.get(f"{calls_url(business_id)}/{call_id}").status_code == 401


def test_an_owner_cannot_read_another_business_calls(api: Api) -> None:
    mine = owner(api)
    other = api.business()
    theirs = add_call(api, other, 0)

    assert api.client.get(calls_url(other)).status_code == 404
    assert api.client.get(f"{calls_url(other)}/{theirs}").status_code == 404
    # Nor through his own business's path.
    assert api.client.get(f"{calls_url(mine)}/{theirs}").status_code == 404


def test_an_unknown_call_is_not_found(api: Api) -> None:
    business_id = owner(api)

    assert api.client.get(f"{calls_url(business_id)}/{uuid.uuid4()}").status_code == 404


def test_the_list_is_newest_first_and_has_no_prompts_or_replies(api: Api) -> None:
    business_id = owner(api)
    older = add_call(api, business_id, 0)
    newer = add_call(
        api,
        business_id,
        5,
        status="timeout",
        model="claude-unpriced",
        output=None,
        input_tokens=None,
        output_tokens=None,
        cost_usd=None,
    )
    add_call(api, api.business(), 10)  # another business, never listed

    response = api.client.get(calls_url(business_id))

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [item["id"] for item in body["items"]] == [str(newer), str(older)]
    first = body["items"][0]
    assert datetime.fromisoformat(first.pop("created_at")) == START + timedelta(minutes=5)
    assert first == {
        "id": str(newer),
        "purpose": "intake_parse",
        "status": "timeout",
        "model": "claude-unpriced",
        "input_tokens": None,
        "output_tokens": None,
        "latency_ms": 900,
        "cost_usd": None,
    }
    assert body["items"][1]["cost_usd"] == "0.003200"
    assert "917-555-0134" not in response.text


def test_the_list_pages_with_a_total(api: Api) -> None:
    business_id = owner(api)
    ids = [add_call(api, business_id, minute) for minute in range(5)]

    response = api.client.get(calls_url(business_id), params={"limit": 2, "offset": 2})

    body = response.json()
    assert body["total"] == 5
    assert (body["limit"], body["offset"]) == (2, 2)
    assert [item["id"] for item in body["items"]] == [str(ids[2]), str(ids[1])]


def test_the_list_filters_by_purpose_and_status(api: Api) -> None:
    business_id = owner(api)
    add_call(api, business_id, 0)
    failed = add_call(api, business_id, 1, status="invalid_output")
    summary = add_call(api, business_id, 2, purpose="weekly_summary")

    by_status = api.client.get(calls_url(business_id), params={"status": "invalid_output"}).json()
    by_purpose = api.client.get(calls_url(business_id), params={"purpose": "weekly_summary"}).json()
    both = api.client.get(
        calls_url(business_id), params={"purpose": "weekly_summary", "status": "invalid_output"}
    ).json()

    assert [item["id"] for item in by_status["items"]] == [str(failed)]
    assert by_status["total"] == 1
    assert [item["id"] for item in by_purpose["items"]] == [str(summary)]
    assert both == {"items": [], "total": 0, "limit": 20, "offset": 0}


def test_bad_paging_or_status_is_unprocessable(api: Api) -> None:
    business_id = owner(api)

    bad: list[dict[str, str | int]] = [
        {"status": "exploded"},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 1_000_001},
    ]
    for params in bad:
        response = api.client.get(calls_url(business_id), params=params)
        assert response.status_code == 422, params


def test_the_detail_has_the_prompts_reply_and_error(api: Api) -> None:
    business_id = owner(api)
    call_id = add_call(
        api, business_id, 0, status="invalid_output", error="reply does not match Extraction"
    )

    response = api.client.get(f"{calls_url(business_id)}/{call_id}")

    assert response.status_code == 200
    # From the owner-route middleware: it holds customer details.
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["input"] == {
        "system": "Read the request.",
        "user": "<request>Ada, 917-555-0134</request>",
    }
    assert body["output"] == '{"fields": []}'
    assert body["error"] == "reply does not match Extraction"
    assert body["status"] == "invalid_output"
    assert body["cost_usd"] == "0.003200"
