"""FastAPI application factory."""

import os

from fastapi import FastAPI

from crm import __version__
from crm.api import api_router


def create_app() -> FastAPI:
    # Typed configuration replaces this direct read in #3.
    is_dev = os.environ.get("APP_ENV", "production") == "development"

    app = FastAPI(
        title="Älgamo CRM",
        version=__version__,
        docs_url="/api/docs" if is_dev else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if is_dev else None,
    )
    app.include_router(api_router, prefix="/api")
    return app
