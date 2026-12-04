"""Importing this package registers every model on Base.metadata."""

from ridedesk.models.ai_call import AiCall
from ridedesk.models.booking import HOLDS_CALENDAR, Booking, BookingSource, BookingStatus
from ridedesk.models.business import Business
from ridedesk.models.config_override import BusinessConfigOverride
from ridedesk.models.driver import Driver
from ridedesk.models.message import Channel, Message, MessageStatus, RecipientKind
from ridedesk.models.owner import Owner, OwnerSession
from ridedesk.models.payment import Payment, PaymentKind
from ridedesk.models.payment_link import OnlinePaymentLink

__all__ = [
    "HOLDS_CALENDAR",
    "AiCall",
    "Booking",
    "BookingSource",
    "BookingStatus",
    "Business",
    "BusinessConfigOverride",
    "Channel",
    "Driver",
    "Message",
    "MessageStatus",
    "OnlinePaymentLink",
    "Owner",
    "OwnerSession",
    "Payment",
    "PaymentKind",
    "RecipientKind",
]
