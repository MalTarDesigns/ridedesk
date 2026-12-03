from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import create_engine

from ridedesk.adapters.registry import build_adapters
from ridedesk.api import v1
from ridedesk.api.public_routes import OriginCache, public_routes
from ridedesk.auth import no_store_for_owners
from ridedesk.login_throttle import LoginThrottle
from ridedesk.rate_limit import PublicLimits
from ridedesk.settings import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API. Run with `uvicorn --factory ridedesk.main:create_app`."""
    settings = settings or get_settings()
    # A short connect timeout keeps /v1/health answering 503 instead of hanging.
    engine = create_engine(
        settings.database_url, pool_pre_ping=True, connect_args={"connect_timeout": 3}
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        app.state.adapters.close()
        engine.dispose()

    app = FastAPI(
        title="RideDesk API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/v1/docs",
        openapi_url="/v1/openapi.json",
    )
    app.state.engine = engine
    app.state.settings = settings
    app.state.adapters = build_adapters(settings)
    app.state.login_throttle = LoginThrottle()
    app.state.public_limits = PublicLimits()
    app.state.origin_cache = OriginCache()
    app.include_router(v1.router)
    app.middleware("http")(public_routes)
    app.middleware("http")(no_store_for_owners)
    return app
