from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from ridedesk.api.deps import AdaptersDep, BusinessDep, ConfigDep, SessionDep
from ridedesk.intake import IntakeParse, parse_intake

router = APIRouter(tags=["intake"])


class IntakeText(BaseModel):
    text: str = Field(min_length=1, max_length=2000, description="The request as typed or dictated")


def get_now() -> datetime:
    """The current time. A dependency, so tests can pin it."""
    return datetime.now(UTC)


@router.post(
    "/businesses/{business_id}/intake/parse",
    response_model=IntakeParse,
    responses={status.HTTP_404_NOT_FOUND: {"description": "No business with that id"}},
)
def parse(
    body: IntakeText,
    business: BusinessDep,
    config: ConfigDep,
    adapters: AdaptersDep,
    session: SessionDep,
    now: Annotated[datetime, Depends(get_now)],
) -> IntakeParse:
    """Read free text into booking form fields, with a confidence for each.

    Nothing is booked. When the AI call fails, the answer is still 200, with
    `fallback: true` and no fields, so the owner fills in the form by hand.
    """
    result = parse_intake(
        session, business.id, business.timezone, config, adapters.llm, body.text, now
    )
    session.commit()  # keep the ai_calls rows, whatever the outcome
    return result
