from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Request, status

from ridedesk.api.customers import is_owner_request, limit_address, limits
from ridedesk.api.deps import AdaptersDep, BusinessDep, ConfigDep, unprocessable
from ridedesk.auth import MaybeOwnerDep
from ridedesk.booking_form import FormError
from ridedesk.pricing import Quote
from ridedesk.quoting import DISTANCE_UNKNOWN, TripDetails, quote_trip

router = APIRouter(tags=["quotes"])


class QuoteOut(Quote):
    miles: Decimal | None = None


@router.post(
    "/businesses/{business_id}/quotes",
    response_model=QuoteOut,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "No business with that id"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "The details cannot be priced; each problem names its field"
        },
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "description": "Too many quotes from this address; see Retry-After"
        },
    },
)
def create_quote(
    details: TripDetails,
    business: BusinessDep,
    config: ConfigDep,
    adapters: AdaptersDep,
    owner: MaybeOwnerDep,
    request: Request,
) -> QuoteOut:
    """Price a trip from the business's rules. Nothing is saved.

    Public, for the widget: limited per address, except for the business's owner.
    """
    if not is_owner_request(owner, business.id, request):
        limit_address(limits(request).quotes, request, datetime.now(UTC))
    try:
        priced = quote_trip(details, config, adapters.maps, business.timezone)
    except FormError as error:
        raise unprocessable(
            [(("body", key), message) for key, message in error.problems]
        ) from error
    if priced.quote is None:
        raise unprocessable(
            [
                (("body", key), DISTANCE_UNKNOWN if key == "distance" else priced.problem or "")
                for key in priced.missing
            ]
        )
    return QuoteOut(**priced.quote.model_dump(), miles=priced.route.miles if priced.route else None)
