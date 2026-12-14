"""The Claude connector's ASGI wiring (#391), added to the FastAPI app by `crm.main`.

Plain Starlette routes on the main app (not a mounted sub-app), so they share its state,
middleware (request id, security headers, audit) and error handlers:

- `/api/mcp`: the MCP endpoint (Streamable HTTP, stateless, JSON responses). Bearer token
  required: without a valid one, 401 with `WWW-Authenticate: Bearer resource_metadata=...`.
- `/api/mcp/oauth/...`: the SDK's OAuth handlers over `CrmOAuthProvider`.
- The RFC 8414 and RFC 9728 metadata, at the path-inserted URLs, the issuer's own
  well-known suffix and the origin's root (for clients that only look there).

Per IP prefix the endpoints count against `mcp_ip`, `mcp_oauth` and (registration)
`mcp_register` before the SDK runs; each tool call also counts per member (`mcp`).
CSRF: exempt by path (bearer tokens and OAuth client authentication, never cookies).
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from types import SimpleNamespace

from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.routes import (
    build_resource_metadata_url,
    create_auth_routes,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.streamable_http_manager import (
    StreamableHTTPASGIApp,
    StreamableHTTPSessionManager,
)
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import Request
from starlette.routing import BaseRoute, Route
from starlette.types import ASGIApp, Receive, Scope, Send

from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError, error_response
from crm.mcp import tokens, urls
from crm.mcp.provider import CrmOAuthProvider
from crm.mcp.tools import Runtime, build_server
from crm.security import ratelimit

logger = logging.getLogger("crm.mcp")


class RateLimited:
    """Count the request against per-IP buckets before the wrapped app runs; 429 like
    every other endpoint (`rate_limited`, Retry-After) when over."""

    def __init__(
        self,
        app: ASGIApp,
        settings: Settings,
        buckets: Sequence[str],
        *,
        route_path: str | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        self.buckets = tuple(buckets)
        # A plain Starlette route leaves scope["route"] unset; the access log and the audit
        # rows take the route's template from there.
        self.route = SimpleNamespace(path=route_path) if route_path else None

    def buckets_for(self, scope: Scope) -> tuple[str, ...]:
        if scope["path"].endswith(urls.ISSUER_PATH + "/register"):
            return (*self.buckets, "mcp_register")
        return self.buckets

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.route is not None:
            scope.setdefault("route", self.route)
        if scope["type"] == "http" and scope["method"] != "OPTIONS":
            request = Request(scope)
            try:
                for bucket in self.buckets_for(scope):
                    await ratelimit.check(request, self.settings, bucket)
            except ApiError as error:
                response = error_response(error.status, error.code, error.headers, error.details)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class SessionRunner:
    """Runs the SDK's session manager (an anyio task group) in a task of its own, so it is
    entered and left in the same task however the app's lifespan is driven (uvicorn runs
    it in one task, the test suite's fixtures in two)."""

    def __init__(self, manager: StreamableHTTPSessionManager) -> None:
        self.manager = manager
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        started = asyncio.Event()

        async def run() -> None:
            async with self.manager.run():
                started.set()
                await self._stop.wait()

        self._task = asyncio.create_task(run(), name="mcp-session-manager")
        waiter = asyncio.create_task(started.wait())
        done, _ = await asyncio.wait({self._task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if self._task in done:
            waiter.cancel()
            self._task.result()  # raises what stopped it

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task


@dataclass(frozen=True)
class Connector:
    routes: list[BaseRoute]
    session_manager: StreamableHTTPSessionManager
    provider: CrmOAuthProvider


def build_connector(
    settings: Settings, db: Database, rate_limiter: ratelimit.RateLimiter
) -> Connector | None:
    """The connector's routes, or None (logged) when APP_BASE_URL cannot be an OAuth
    issuer (http:// other than localhost). Production requires https:// anyway."""
    issuer = AnyHttpUrl(urls.issuer_url(settings))
    resource = AnyHttpUrl(urls.resource_url(settings))
    provider = CrmOAuthProvider(settings, db)
    try:
        auth_routes = create_auth_routes(
            provider=provider,
            issuer_url=issuer,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=tokens.SCOPES, default_scopes=tokens.SCOPES
            ),
            revocation_options=RevocationOptions(enabled=True),
        )
    except ValueError:
        logger.warning("the Claude connector is off: APP_BASE_URL is not https://")
        return None

    server = build_server(Runtime(db=db, settings=settings, rate_limiter=rate_limiter))
    # Builds the session manager (`server.session_manager`); the Starlette app it returns
    # is not used. DNS-rebinding protection is off: it guards unauthenticated local
    # servers, while every request here needs a bearer token, which a browser never adds.
    server.streamable_http_app(
        streamable_http_path=urls.MCP_PATH,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    session_manager = server.session_manager

    metadata_url = build_resource_metadata_url(resource)
    endpoint = RateLimited(
        AuthenticationMiddleware(
            AuthContextMiddleware(
                RequireAuthMiddleware(
                    StreamableHTTPASGIApp(session_manager), tokens.REQUIRED_SCOPES, metadata_url
                )
            ),
            backend=BearerAuthBackend(
                ProviderTokenVerifier(provider), resource_server_url=resource
            ),
        ),
        settings,
        ["mcp_ip"],
        route_path=urls.MCP_PATH,
    )

    as_metadata = auth_routes[0]
    if not isinstance(as_metadata, Route) or as_metadata.path != urls.AUTHORIZATION_SERVER_METADATA:
        raise RuntimeError("the MCP SDK's first auth route is no longer its metadata")
    [pr_metadata] = create_protected_resource_routes(
        resource_url=resource,
        authorization_servers=[issuer],
        scopes_supported=tokens.SCOPES,
        resource_name="Älgamo CRM",
    )
    routes: list[BaseRoute] = [
        Route(urls.MCP_PATH, endpoint=endpoint),
        # The issuer's endpoints, each at its full path (no mount: the public API stays the
        # app's only one), and its metadata at the issuer's own well-known suffix.
        *(
            Route(
                urls.ISSUER_PATH + route.path,
                endpoint=RateLimited(
                    route.endpoint,
                    settings,
                    ["mcp_oauth"],
                    route_path=urls.ISSUER_PATH + route.path,
                ),
                methods=sorted(route.methods or ["GET"]),
            )
            for route in auth_routes
        ),
        # RFC 8414 §3.1 (path inserted) and the origin's root, for clients that only
        # look there.
        _alias(urls.AUTHORIZATION_SERVER_METADATA + urls.ISSUER_PATH, as_metadata),
        _alias(urls.AUTHORIZATION_SERVER_METADATA, as_metadata),
        pr_metadata,
        _alias(urls.PROTECTED_RESOURCE_METADATA, pr_metadata),
    ]
    return Connector(routes=routes, session_manager=session_manager, provider=provider)


def _alias(path: str, route: BaseRoute) -> Route:
    if not isinstance(route, Route):
        raise TypeError("only a Route can be aliased")
    return Route(path, endpoint=route.endpoint, methods=sorted(route.methods or ["GET"]))
