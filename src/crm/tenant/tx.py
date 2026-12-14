"""Transactions with the row-level security context set (R3).

Every unit of work on organization data runs in one of these. Each opens a transaction
on the pool (as crm_app) and sets the context with `set_config(name, value, true)`, the
parameterized form of `SET LOCAL`: the values vanish at commit or rollback, so a pooled
connection never carries an organization into the next transaction.

- `org_tx(ctx, source)`: a request in an organization (actor_type `user`).
- `system_tx(db, org_id, source)`: an arq job for one organization (actor_type `system`).
  Jobs open one transaction per organization; there is no bypass role.
- `integration_tx(db, org_id)`: a public API request made with an organization's API key
  (#135, actor_type `integration`, source `api`). The organization comes from the key.
- `user_tx(db, user_id)`: only `app.user_id`, for the user's own membership list.
- `bootstrap_tx(db, org_id, user_id, source)`: only for flows where the user has no
  membership yet (invitation acceptance #25, organization creation #28).
  tests/unit/test_tx_import_guard.py fails if any other module imports it.
- `unsafe_cross_org(db, reason=...)`: no organization at all, for the few flows that
  look across organizations through SECURITY DEFINER functions (invitation lookup,
  organization creation). Its reason is logged; the guard test limits where it is used.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Literal
from uuid import UUID

import psycopg
from psycopg.rows import DictRow

from crm.core.db import Database
from crm.core.logging import request_id_var

if TYPE_CHECKING:
    from crm.tenant.context import OrgContext

logger = logging.getLogger("crm.tenant")

Connection = psycopg.AsyncConnection[DictRow]
Source = Literal[
    "ui",
    "import",
    "api",
    "email-sync",
    "system",
    "handover",
    "seed",
    "quick_add",
    "merge",
    "merge_undo",
    "import_undo",
    # A deal moved because one of its quotes was sent (#119).
    "quote",
    # One-off data migrations run from the CLI (quotes-backfill, #119): "Migrering".
    "migration",
    # A website form (#123): the history's source is `inbound_form:<endpoint id>`, which
    # the timeline names "Webbformulär: <endpoint name>".
    "inbound_form",
    # A deal moved because a meeting was booked (#128): "Kalendersynk".
    "calendar_sync",
    # What the IMAP poll noticed (#126): a draft sent, a reply, a failed sign-in.
    # The timeline names it "IMAP-synk".
    "imap_sync",
    # What the Gmail metadata sync noticed (#125): "Gmail-synk".
    "gmail_sync",
    # A member reading through the Claude connector (#391): "via Claude".
    "mcp",
    # The newsletter sync to the organization's ESP (#141): "Nyhetsbrevssynk".
    "newsletter_sync",
    # A website newsletter signup (#143): "Anmälan till nyhetsbrevet".
    "newsletter_signup",
]
ActorType = Literal["user", "system", "integration", "support"]

_SET_CONTEXT = """
select set_config('app.org_id', %(org_id)s, true),
       set_config('app.user_id', %(user_id)s, true),
       set_config('app.actor_type', %(actor_type)s, true),
       set_config('app.source', %(source)s, true),
       set_config('app.request_id', %(request_id)s, true)
"""


async def set_context(
    conn: Connection,
    *,
    org_id: UUID | None,
    user_id: UUID | None,
    actor_type: ActorType,
    source: Source,
    request_id: str | None = None,
) -> None:
    """Set the transaction-local context. Must run inside a transaction."""
    await conn.execute(
        _SET_CONTEXT,
        {
            "org_id": str(org_id) if org_id else "",
            "user_id": str(user_id) if user_id else "",
            "actor_type": actor_type,
            "source": source,
            "request_id": request_id or request_id_var.get() or "",
        },
    )


@asynccontextmanager
async def _tx(
    db: Database,
    *,
    org_id: UUID | None,
    user_id: UUID | None,
    actor_type: ActorType,
    source: Source,
    request_id: str | None = None,
) -> AsyncIterator[Connection]:
    async with db.transaction() as conn:
        await set_context(
            conn,
            org_id=org_id,
            user_id=user_id,
            actor_type=actor_type,
            source=source,
            request_id=request_id,
        )
        yield conn
        if org_id is not None:
            # The webhook outbox (#137): this transaction's record changes become
            # deliveries before it commits, so a change and its event commit together.
            from crm.webhooks import outbox

            await outbox.flush(conn, org_id)


@asynccontextmanager
async def org_tx(
    ctx: "OrgContext", source: Source = "ui", *, audit: bool = True
) -> AsyncIterator[Connection]:
    """The transaction for a request in `ctx.org`: RLS shows only that organization.

    In a mutating request the first `org_tx` also writes the request's `http.request`
    audit row just before its commit (#19), so no change commits without it. `audit=False`
    is for bookkeeping outside the request's own work (activity timestamps).
    """
    from crm.audit import service as audit_service

    wrote_audit = False
    async with _tx(
        ctx.db,
        org_id=ctx.org.id,
        user_id=ctx.user.id,
        # "support" for a platform admin working through a support grant (#33).
        actor_type="support" if getattr(ctx, "support", None) else "user",
        source=source,
        request_id=ctx.request_id,
    ) as conn:
        yield conn
        if audit:
            wrote_audit = await audit_service.record_request_in_tx(conn, ctx)
    if wrote_audit:
        request = audit_service.current_request.get()
        if request is not None:
            request.written = True


@asynccontextmanager
async def system_tx(
    db: Database, org_id: UUID, source: Source = "system"
) -> AsyncIterator[Connection]:
    """A background job's transaction for one organization."""
    async with _tx(db, org_id=org_id, user_id=None, actor_type="system", source=source) as conn:
        yield conn


@asynccontextmanager
async def integration_tx(
    db: Database, org_id: UUID, request_id: str | None = None, *, source: str = "api"
) -> AsyncIterator[Connection]:
    """Work on behalf of an integration, actor_type `integration`, no user: a public API
    request in the organization its API key belongs to (#135; RLS shows only that
    organization, exactly as for a member), or a job for a website form (#123) with
    `source` such as `inbound_form:<endpoint id>`."""
    async with _tx(
        db,
        org_id=org_id,
        user_id=None,
        actor_type="integration",
        source=source,  # type: ignore[arg-type]
        request_id=request_id,
    ) as conn:
        yield conn


@asynccontextmanager
async def mcp_tx(
    db: Database, org_id: UUID, user_id: UUID | None, request_id: str | None = None
) -> AsyncIterator[Connection]:
    """The Claude connector's own work in one organization (#391), source `mcp`: its codes,
    tokens and grants, before (or without) a member's OrgContext. With `user_id` the actor
    is that member, the one the grant belongs to; without, the system (a reused token
    revoking its grant)."""
    async with _tx(
        db,
        org_id=org_id,
        user_id=user_id,
        actor_type="user" if user_id is not None else "system",
        source="mcp",
        request_id=request_id,
    ) as conn:
        yield conn


@asynccontextmanager
async def user_tx(db: Database, user_id: UUID) -> AsyncIterator[Connection]:
    """Only the user is set: RLS shows the user's own memberships and their organizations."""
    async with _tx(db, org_id=None, user_id=user_id, actor_type="user", source="ui") as conn:
        yield conn


@asynccontextmanager
async def bootstrap_tx(
    db: Database, org_id: UUID, user_id: UUID, source: Source
) -> AsyncIterator[Connection]:
    """Organization context for a user who is not a member yet (#25, #28 only)."""
    async with _tx(db, org_id=org_id, user_id=user_id, actor_type="user", source=source) as conn:
        yield conn


@asynccontextmanager
async def unsafe_cross_org(db: Database, *, reason: str) -> AsyncIterator[Connection]:
    """A transaction without any organization (see the module docstring)."""
    if not reason.strip():
        raise ValueError("unsafe_cross_org needs a reason")
    logger.info("cross-organization transaction", extra={"reason": reason})
    async with _tx(db, org_id=None, user_id=None, actor_type="system", source="system") as conn:
        yield conn
