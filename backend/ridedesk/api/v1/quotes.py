from decimal import Decimal

from fastapi import APIRouter, status

from ridedesk.api.deps import AdaptersDep, BusinessDep, ConfigDep, unprocessable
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
    },
)
def create_quote(
    details: TripDetails, business: BusinessDep, config: ConfigDep, adapters: AdaptersDep
) -> QuoteOut:
    """Price a trip from the business's rules. Nothing is saved."""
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
