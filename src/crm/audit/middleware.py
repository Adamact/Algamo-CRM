"""Every mutating request (POST/PUT/PATCH/DELETE) gets exactly one `http.request` row, and
so does every request of the platform admin in a support session (#33), reads included, so
an owner sees what was looked at (security review 2026-12-12).

A successful org-scoped change writes it inside its `org_tx`, atomically with the change.
For everything else (denied, failed, sign-in and sign-out, requests outside an
organization) this middleware writes it after the response, in its own transaction. The
request body is never stored; the route is the template, never the raw path.
"""

import logging

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from crm.audit.ip import truncate_ip
from crm.audit.service import MUTATING_METHODS, AuditRequest, current_request, write_request_row
from crm.core.logging import request_id_var, user_id_var

logger = logging.getLogger("crm.audit")

USER_AGENT_MAX = 300

# Paths whose requests are audited by more specific rows instead (path -> how).
OWN_AUDIT_PATHS: dict[str, str] = {
    # The Claude connector (#391): MCP messages are POSTs; each tool call (reading or, with
    # the write scope, changing records) writes `mcp.tool_called` in its organization, and
    # a change's own history row has source `mcp`. The other messages read nothing.
    "/api/mcp": "mcp.tool_called per tool call (crm.mcp.tools)",
}


class AuditMiddleware:
    """Pure ASGI middleware, inside RequestContextMiddleware (it needs the request id)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in OWN_AUDIT_PATHS:
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        user_agent = headers.get(b"user-agent", b"").decode("latin-1")[:USER_AGENT_MAX] or None
        client = scope.get("client")
        request = AuditRequest(
            scope=scope,
            method=scope["method"],
            ip_truncated=truncate_ip(client[0] if client else None),
            user_agent=user_agent,
        )
        token = current_request.set(request)
        status: int | None = None

        async def send_with_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        except Exception:
            await self._finish(scope, request, status or 500)
            raise
        else:
            await self._finish(scope, request, status)
        finally:
            current_request.reset(token)

    async def _finish(self, scope: Scope, request: AuditRequest, status: int | None) -> None:
        if request.written:
            return
        # A read is only audited in a support session (get_org_context marks it).
        if request.method not in MUTATING_METHODS and not request.extra.get("support"):
            return
        app = scope.get("app")
        db = getattr(getattr(app, "state", None), "db", None)
        if db is None:
            return
        try:
            await write_request_row(
                db,
                request,
                status=status,
                actor_user_id=user_id_var.get(),
                request_id=request_id_var.get(),
            )
            request.written = True
        except Exception:
            # The response is already sent; an unwritable audit row must be noticed.
            logger.error("could not write the audit row of a request", exc_info=True)
