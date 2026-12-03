"""Importing this package registers every model on Base.metadata."""

from ridedesk.models.ai_call import AiCall
from ridedesk.models.booking import Booking, BookingSource, BookingStatus
from ridedesk.models.business import Business
from ridedesk.models.config_override import BusinessConfigOverride

__all__ = [
    "AiCall",
    "Booking",
    "BookingSource",
    "BookingStatus",
    "Business",
    "BusinessConfigOverride",
]
