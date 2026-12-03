"""The owner's log of AI calls: what each cost, and what went in and came out.

Prompts and replies hold customer details, so they appear only on the detail
route, never in the list, and nothing here logs them.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from ridedesk.adapters.llm import LlmStatus
from ridedesk.api.deps import SessionDep
from ridedesk.auth import OwnedBusinessIdDep, get_owned_business_id
from ridedesk.models import AiCall

router = APIRouter(
    tags=["ai calls"],
    dependencies=[Depends(get_owned_business_id)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Not logged in"},
        status.HTTP_404_NOT_FOUND: {"description": "Not the logged-in owner's business or call"},
    },
)

PATH = "/businesses/{business_id}/ai-calls"
CallStatus = Literal["ok"] | LlmStatus


class AiCallSummary(BaseModel):
    """One call without its prompts or reply, so a list never carries customer details."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    purpose: str
    status: str
    model: str
    input_tokens: int | None = Field(description="Null when no reply came back")
    output_tokens: int | None
    latency_ms: int
    cost_usd: Decimal | None = Field(
        description="Null when the model is not in the price table or the usage is unknown"
    )


class AiCallDetail(AiCallSummary):
    input: dict[str, Any] = Field(description="The prompts, as {system, user}")
    output: str | None = Field(description="The reply exactly as received")
    error: str | None


class AiCallPage(BaseModel):
    items: list[AiCallSummary]
    total: int = Field(description="Calls matching the filters, across all pages")
    limit: int
    offset: int


@router.get(PATH, response_model=AiCallPage)
def list_ai_calls(
    business_id: OwnedBusinessIdDep,
    session: SessionDep,
    purpose: Annotated[str | None, Query(max_length=64)] = None,
    status: CallStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AiCallPage:
    """The business's AI calls, newest first."""
    where = [AiCall.business_id == business_id]
    if purpose is not None:
        where.append(AiCall.purpose == purpose)
    if status is not None:
        where.append(AiCall.status == status)
    total = session.scalar(select(func.count()).select_from(AiCall).where(*where)) or 0
    rows = session.scalars(
        select(AiCall)
        .where(*where)
        .order_by(AiCall.created_at.desc(), AiCall.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return AiCallPage(
        items=[AiCallSummary.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(f"{PATH}/{{call_id}}", response_model=AiCallDetail)
def get_ai_call(
    business_id: OwnedBusinessIdDep, call_id: uuid.UUID, session: SessionDep, response: Response
) -> AiCallDetail:
    """One call with its prompts, reply and error."""
    call = session.get(AiCall, call_id)
    # Scoped by business too, so another tenant's call id is simply not found.
    if call is None or call.business_id != business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such AI call")
    # It holds customer details: no browser or proxy should keep a copy.
    response.headers["Cache-Control"] = "no-store"
    return AiCallDetail.model_validate(call)
