"""Writing the audit log.

- `log_audit(conn, ctx, action, ...)`: a semantic action (member.invited, records.exported,
  …) in the caller's transaction, so it commits or rolls back with the change it describes.
- `record_request_in_tx(conn, ctx)`: the `http.request` row of a mutating request, written
  by `org_tx` just before its commit (no change commits without its audit row).
- `write_request_row(...)`: the `http.request` row of a mutating request that never
  committed an `org_tx` (denied, failed, sign-in, …); written by the audit middleware
  after the response, in its own transaction.
"""

import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from psycopg.types.json import Jsonb
from starlette.types import Scope

from crm.audit.actions import validate_metadata
from crm.core.middleware import _route_template

if TYPE_CHECKING:
    from crm.core.db import Database
    from crm.tenant.context import OrgContext
    from crm.tenant.tx import Connection

logger = logging.getLogger("crm.audit")

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


@dataclass
class AuditRequest:
    """The request being handled (set by the audit middleware). Only a mutating one, or
    one in a support session, gets an `http.request` row."""

    scope: Scope
    method: str
    ip_truncated: str | None
    user_agent: str | None
    # Set by get_org_context once the caller's membership is resolved.
    org_id: UUID | None = None
    # True once its http.request row has been committed.
    written: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


current_request: ContextVar[AuditRequest | None] = ContextVar("audit_request", default=None)


def path_ids(scope: Scope) -> dict[str, str]:
    """Path parameters named `*_id` with UUID values; nothing else from the path."""
    params = scope.get("path_params") or {}
    return {
        name: str(value)
        for name, value in params.items()
        if name.endswith("_id") and _UUID.fullmatch(str(value))
    }


def outcome_for(status: int | None) -> str:
    """401/403/404 are `denied`; any other error status (or none at all) is `error`."""
    if status in (401, 403, 404):
        return "denied"
    if status is None or status >= 400:
        return "error"
    return "success"


_INSERT = """
insert into audit_log
    (organization_id, actor_user_id, actor_type, action, target_type, target_id,
     http_method, route, status_code, outcome, request_id, metadata, ip_truncated, user_agent)
values
    (%(organization_id)s, %(actor_user_id)s, %(actor_type)s, %(action)s, %(target_type)s,
     %(target_id)s, %(http_method)s, %(route)s, %(status_code)s, %(outcome)s, %(request_id)s,
     %(metadata)s, %(ip_truncated)s, %(user_agent)s)
"""


async def log_audit(
    conn: "Connection",
    ctx: "OrgContext",
    action: str,
    target: tuple[str, UUID] | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Record a semantic action in the caller's transaction. Raises on an unknown action
    or forbidden metadata; a failing insert rolls the caller's change back."""
    await log_audit_as(
        conn,
        organization_id=ctx.org.id,
        actor_user_id=ctx.user.id,
        # "support" in a support session (#33); "integration" for a job on behalf of a
        # website form (#123) or a public API write (#136); stand-in contexts are "user".
        actor_type=getattr(ctx, "actor_type", "user"),
        request_id=ctx.request_id,
        action=action,
        target=target,
        metadata=metadata,
    )


async def log_audit_as(
    conn: "Connection",
    *,
    organization_id: UUID,
    actor_user_id: UUID | None,
    actor_type: str,
    request_id: str | None,
    action: str,
    target: tuple[str, UUID] | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """`log_audit` with an explicit actor, for work outside a member's OrgContext: the
    platform admin or the system creating an organization (#28)."""
    request = current_request.get()
    await conn.execute(
        _INSERT,
        {
            "organization_id": organization_id,
            "actor_user_id": actor_user_id,
            "actor_type": actor_type,
            "action": action,
            "target_type": target[0] if target else None,
            "target_id": target[1] if target else None,
            "http_method": None,
            "route": None,
            "status_code": None,
            "outcome": "success",
            "request_id": request_id,
            "metadata": Jsonb(validate_metadata(action, metadata)),
            "ip_truncated": request.ip_truncated if request else None,
            "user_agent": request.user_agent if request else None,
        },
    )


def _actor_type(request: AuditRequest) -> str:
    # A public API key (#136): the change was made by an integration, never by a person.
    if request.extra.get("api_key"):
        return "integration"
    # A sessionless caller the handler vouched for (e.g. system:graph-webhook, #84).
    if request.extra.get("actor"):
        return "system"
    # A platform admin in a support session (#33) is the support actor.
    return "support" if request.extra.get("support") else "user"


def _request_row(
    request: AuditRequest,
    *,
    organization_id: UUID | None,
    actor_user_id: UUID | str | None,
    status: int | None,
    outcome: str,
    request_id: str | None,
    target: tuple[str, UUID] | None = None,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {"path_ids": path_ids(request.scope)}
    for name in ("actor", "api_key"):
        if request.extra.get(name):
            metadata[name] = request.extra[name]
    return {
        "organization_id": organization_id,
        "actor_user_id": actor_user_id,
        "actor_type": _actor_type(request),
        "action": "http.request",
        "target_type": target[0] if target else None,
        "target_id": target[1] if target else None,
        "http_method": request.method,
        "route": _route_template(request.scope),
        "status_code": status,
        "outcome": outcome,
        "request_id": request_id,
        "metadata": Jsonb(validate_metadata("http.request", metadata)),
        "ip_truncated": request.ip_truncated,
        "user_agent": request.user_agent,
    }


async def record_request_in_tx(conn: "Connection", ctx: "OrgContext") -> bool:
    """Write the http.request row of a mutating request inside `org_tx`, once per request.
    Returns whether it wrote one (the caller marks it written after the commit)."""
    request = current_request.get()
    if request is None or request.written or request.method not in MUTATING_METHODS:
        return False
    await conn.execute(
        _INSERT,
        _request_row(
            request,
            organization_id=ctx.org.id,
            actor_user_id=ctx.user.id,
            status=None,
            outcome="success",
            request_id=ctx.request_id,
        ),
    )
    return True


async def record_integration_request_in_tx(
    conn: "Connection",
    organization_id: UUID,
    request_id: str | None,
    *,
    status: int,
    target: tuple[str, UUID] | None = None,
) -> bool:
    """The http.request row of a public API write (#136), inside its transaction like
    `record_request_in_tx`: actor `integration`, the key in the metadata (set by the
    API's authentication), the record in `target_type`/`target_id`. Returns whether it
    wrote one; the caller marks it written after the commit."""
    request = current_request.get()
    if request is None or request.written or request.method not in MUTATING_METHODS:
        return False
    await conn.execute(
        _INSERT,
        _request_row(
            request,
            organization_id=organization_id,
            actor_user_id=None,
            status=status,
            outcome="success",
            request_id=request_id,
            target=target,
        ),
    )
    return True


async def write_request_row(
    db: "Database",
    request: AuditRequest,
    *,
    status: int | None,
    actor_user_id: str | None,
    request_id: str | None,
) -> None:
    """The middleware's row: in the organization if one was resolved, else platform-level."""
    row = _request_row(
        request,
        organization_id=request.org_id,
        actor_user_id=actor_user_id,
        status=status,
        outcome=outcome_for(status),
        request_id=request_id,
    )
    async with db.transaction() as conn:
        if request.org_id is not None:
            await conn.execute(
                "select set_config('app.org_id', %s, true), set_config('app.user_id', %s, true)",
                (str(request.org_id), actor_user_id or ""),
            )
            await conn.execute(_INSERT, row)
            return
        await conn.execute(
            "select crm_insert_platform_audit(%(actor_user_id)s, %(actor_type)s, %(action)s,"
            " %(http_method)s, %(route)s, %(status_code)s, %(outcome)s, %(request_id)s,"
            " %(metadata)s, %(ip_truncated)s, %(user_agent)s)",
            row,
        )


async def log_platform_audit(
    conn: "Connection",
    action: str,
    *,
    actor_user_id: UUID | None,
    metadata: dict[str, Any] | None = None,
    outcome: str = "success",
) -> None:
    """A platform-level row (no organization) for an account action: session revocations
    (#107). The actor is the user, or the system when None. Metadata is checked against
    the catalog like `log_audit`."""
    from crm.core.logging import request_id_var

    request = current_request.get()
    await conn.execute(
        "select crm_insert_platform_audit(%s, %s, %s, null, null, null, %s, %s, %s, %s, %s)",
        (
            actor_user_id,
            "user" if actor_user_id else "system",
            action,
            outcome,
            request_id_var.get(),
            Jsonb(validate_metadata(action, metadata)),
            request.ip_truncated if request else None,
            request.user_agent if request else None,
        ),
    )
