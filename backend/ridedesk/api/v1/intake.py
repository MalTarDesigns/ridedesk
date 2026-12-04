from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from ridedesk.api.deps import AdaptersDep, BusinessDep, ConfigDep, SessionDep, require_owner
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
    # Each parse is a paid model call, so it is the owner's (S-5 adds owner auth).
    dependencies=[Depends(require_owner)],
    responses={
        status.HTTP_403_FORBIDDEN: {"description": "Only the owner may parse a request"},
        status.HTTP_404_NOT_FOUND: {"description": "No business with that id"},
    },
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
    try:
        return parse_intake(
            session, business.id, business.timezone, config, adapters.llm, body.text, now
        )
    finally:
        session.commit()  # keep the ai_calls rows, whatever happens after the call
