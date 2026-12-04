from fastapi import APIRouter

from ridedesk.api.v1 import (
    ai_calls,
    auth,
    bookings,
    drivers,
    health,
    inbox,
    intake,
    jobs,
    messages,
    payments,
    public_config,
    quotes,
    reminders,
    reports,
    settings,
    webhooks,
)

router = APIRouter(prefix="/v1")
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(quotes.router)
router.include_router(bookings.router)
router.include_router(intake.router)
router.include_router(messages.router)
router.include_router(drivers.router)
router.include_router(inbox.router)
router.include_router(settings.router)
router.include_router(public_config.router)
router.include_router(payments.router)
router.include_router(webhooks.router)
router.include_router(reminders.router)
router.include_router(jobs.router)
router.include_router(reports.router)
router.include_router(ai_calls.router)
