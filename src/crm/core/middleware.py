"""Request middleware: request ids, one access log line per request, the 500 handler and
the CSRF Origin check."""

import json
import logging
import re
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from crm.core.logging import request_id_var

logger = logging.getLogger("crm.access")
error_logger = logging.getLogger("crm.error")

REQUEST_ID_HEADER = b"x-request-id"
# nginx's $request_id is 32 hex chars; accept uuid-like ids, reject anything else.
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
UNMATCHED_ROUTE = "<unmatched>"


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == REQUEST_ID_HEADER:
            candidate = value.decode("latin-1")
            return candidate if _REQUEST_ID_RE.fullmatch(candidate) else None
    return None


def _route_template(scope: Scope) -> str:
    """The matched route's full template (e.g. /api/companies/{id}), never the raw path.

    FastAPI puts the matched route in scope["route"], but for included routers its
    template lacks the router prefixes (/api). The prefix is recovered by rendering the
    route's own template with the matched path params and stripping that from the path.
    """
    route: Any = scope.get("route")
    template = getattr(route, "path_format", None) or getattr(route, "path", None)
    path = scope.get("path")
    if not isinstance(template, str) or not isinstance(path, str):
        return UNMATCHED_ROUTE
    try:
        rendered = template.format(**{k: str(v) for k, v in scope.get("path_params", {}).items()})
    except (KeyError, IndexError, ValueError):
        return UNMATCHED_ROUTE
    if not path.endswith(rendered):
        return UNMATCHED_ROUTE
    return path[: len(path) - len(rendered)] + template


class RequestContextMiddleware:
    """Pure ASGI middleware, outermost inside Starlette's ServerErrorMiddleware."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or str(uuid.uuid4())
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = [(k, v) for k, v in message.get("headers", []) if k != REQUEST_ID_HEADER]
                headers.append((REQUEST_ID_HEADER, request_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            error_logger.exception(
                "unhandled error",
                extra={"method": scope["method"], "route": _route_template(scope)},
            )
            status = 500
            if not response_started:
                await _send_internal_error(send_with_request_id, request_id)
        finally:
            logger.info(
                "request",
                extra={
                    "method": scope["method"],
                    "route": _route_template(scope),
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(token)


UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _origin_of(url: str) -> str | None:
    """`scheme://host[:port]` of a URL (lower-case), or None if it is not absolute."""
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


class OriginCheckMiddleware:
    """CSRF defence next to SameSite=Lax cookies: a state-changing request must carry an
    `Origin` (or, failing that, `Referer`) equal to APP_BASE_URL; otherwise 403
    `csrf_failed`. Browsers always send Origin on cross-site POST/PUT/PATCH/DELETE."""

    def __init__(self, app: ASGIApp, base_url: str) -> None:
        self.app = app
        expected = _origin_of(base_url)
        if expected is None:
            raise ValueError("APP_BASE_URL must be an absolute URL")
        self.expected = expected

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in UNSAFE_METHODS:
            headers = dict(scope.get("headers", []))
            source = headers.get(b"origin") or headers.get(b"referer")
            origin = _origin_of(source.decode("latin-1")) if source else None
            if origin != self.expected:
                await _send_error(send, 403, "csrf_failed", request_id_var.get())
                return
        await self.app(scope, receive, send)


async def _send_error(send: Send, status: int, code: str, request_id: str | None) -> None:
    body = json.dumps({"error": {"code": code, "request_id": request_id}}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _send_internal_error(send: Send, request_id: str) -> None:
    body = json.dumps({"error": {"code": "internal_error", "request_id": request_id}}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 500,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
