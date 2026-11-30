"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from crm import __version__
from crm.api import api_router
from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.core.logging import configure_logging
from crm.core.middleware import RequestContextMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db: Database = app.state.db
    # Raises UnsafeDatabaseRole, so the API refuses to start, if DATABASE_URL connects as
    # a superuser or a BYPASSRLS role.
    await db.open()
    try:
        yield
    finally:
        await db.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    is_dev = settings.app_env == "development"

    app = FastAPI(
        title="Älgamo CRM",
        version=__version__,
        docs_url="/api/docs" if is_dev else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if is_dev else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = Database(
        settings.database_url.get_secret_value(), max_size=settings.database_pool_max_size
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router, prefix="/api")
    return app
