"""FastAPI application factory."""

from fastapi import FastAPI

from crm import __version__
from crm.api import api_router
from crm.core.config import Settings, get_settings
from crm.core.logging import configure_logging
from crm.core.middleware import RequestContextMiddleware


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
    )
    app.state.settings = settings
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router, prefix="/api")
    return app
