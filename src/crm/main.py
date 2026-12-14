"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from crm import __version__
from crm.api import build_api_router
from crm.api.auth import test_login_enabled
from crm.audit.middleware import AuditMiddleware
from crm.auth.google import GoogleClient
from crm.auth.microsoft import MicrosoftClient
from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.core.errors import install_error_handlers
from crm.core.logging import configure_logging
from crm.core.middleware import RequestContextMiddleware
from crm.mcp.app import Connector, SessionRunner, build_connector
from crm.public_api import MOUNT_PATH, create_public_api
from crm.security.csrf import CsrfMiddleware
from crm.security.headers import ApiSecurityHeadersMiddleware
from crm.security.keyring import check_keyring_at_startup
from crm.security.ratelimit import RateLimiter
from crm.worker.queue import JobQueue, set_default_queue


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db: Database = app.state.db
    queue: JobQueue = app.state.queue
    # Production and staging refuse to start without valid TOKEN_ENCRYPTION_KEYS (#108).
    check_keyring_at_startup(app.state.settings)
    # Raises UnsafeDatabaseRole, so the API refuses to start, if DATABASE_URL connects as
    # a superuser or a BYPASSRLS role.
    await db.open()
    # Connects lazily: the API starts even when Redis (and so the worker) is down.
    await queue.open()
    set_default_queue(queue)
    # The Claude connector's MCP sessions (#391): one task group for the app.
    connector: Connector | None = app.state.mcp_connector
    sessions = SessionRunner(connector.session_manager) if connector is not None else None
    if sessions is not None:
        await sessions.start()
    try:
        yield
    finally:
        if sessions is not None:
            await sessions.stop()
        set_default_queue(None)
        await app.state.microsoft.aclose()
        await app.state.google.aclose()
        await app.state.rate_limiter.aclose()
        await queue.close()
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
    install_error_handlers(app)
    # add_middleware wraps from the inside out: RequestContextMiddleware is outermost, so
    # a CSRF rejection still gets a request id and an access log line.
    app.add_middleware(CsrfMiddleware, base_url=settings.app_base_url)
    app.add_middleware(ApiSecurityHeadersMiddleware)
    # Inside the request context (request id), outside the CSRF check: a rejected
    # cross-site POST is a mutating request too and gets its audit row.
    app.add_middleware(AuditMiddleware)
    app.state.queue = JobQueue(settings.redis_url.get_secret_value())
    # Rate limits on sensitive endpoints (#109); connects lazily, fails open.
    app.state.rate_limiter = RateLimiter(settings.redis_url.get_secret_value())
    # Sign in with Microsoft (#7). Tests replace it with one on an httpx.MockTransport.
    app.state.microsoft = MicrosoftClient(settings)
    # Sign in with Google (#124), likewise.
    app.state.google = GoogleClient(settings)
    app.add_middleware(RequestContextMiddleware)
    # The public REST API (#135): its own app, OpenAPI document and API-key auth; it shares
    # this app's state and middleware. Mounted first, so /api/v1/... never reaches /api.
    app.mount(MOUNT_PATH, create_public_api(app.state))
    # Built once per process and shared by every app (#368).
    api_router = build_api_router(with_test_login=test_login_enabled(settings))
    app.include_router(api_router, prefix="/api")
    # The Claude connector (#391): /api/mcp, its OAuth endpoints and their metadata.
    app.state.mcp_connector = build_connector(settings, app.state.db, app.state.rate_limiter)
    if app.state.mcp_connector is not None:
        app.router.routes.extend(app.state.mcp_connector.routes)
    return app
