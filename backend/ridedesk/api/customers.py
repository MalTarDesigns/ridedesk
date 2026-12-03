"""Telling the business's owner apart from a customer on the public routes."""

import uuid
from datetime import datetime

from fastapi import HTTPException, Request, status

from ridedesk.api.public_routes import client_address
from ridedesk.auth import is_same_origin
from ridedesk.models import Owner
from ridedesk.rate_limit import PublicLimits, SlidingWindow


def is_owner_request(owner: Owner | None, business_id: uuid.UUID, request: Request) -> bool:
    """The business's own owner, from its own site (the rule of the owner routes'
    Origin check). Anyone else, the owner's cookie on another site included, is
    treated as a customer: limited, and given a receipt rather than the booking."""
    return owner is not None and owner.business_id == business_id and is_same_origin(request)


def limits(request: Request) -> PublicLimits:
    public: PublicLimits = request.app.state.public_limits
    return public


def too_many(wait: int, message: str = "Too many requests. Try again later.") -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, message, headers={"Retry-After": str(wait)}
    )


def limit_address(window: SlidingWindow, request: Request, now: datetime) -> None:
    """429 when this address has used up its share of `window`."""
    wait = window.take(f"ip:{client_address(request)}", now)
    if wait is not None:
        raise too_many(wait)
