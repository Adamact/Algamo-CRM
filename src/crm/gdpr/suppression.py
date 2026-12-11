"""The GDPR suppression list (#116): addresses of erased people, as per-organization keyed
hashes. Mail sync, imports and contact creation ask `is_suppressed` (#112), so an erased
person does not come back. Each organization is its own controller: a suppression in one
organization says nothing about another.
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING
from uuid import UUID

from crm.core.config import Settings
from crm.gdpr.email_hash import SuppressionKeyMissing, email_hash
from crm.tenant.tx import Connection

if TYPE_CHECKING:
    from crm.tenant.context import OrgContext


async def add_suppressions(
    conn: Connection,
    org_id: UUID,
    hashes: Iterable[str],
    *,
    reason: str,
    created_by: UUID | None,
) -> int:
    """One row per hash; a hash that is already there stays as it is. Returns how many
    were added."""
    added = 0
    for value in dict.fromkeys(hashes):
        cur = await conn.execute(
            "insert into gdpr_suppressions (organization_id, email_hash, reason, created_by)"
            " values (%s, %s, %s, %s) on conflict (organization_id, email_hash) do nothing",
            (org_id, value, reason, created_by),
        )
        added += cur.rowcount
    return added


async def suppressed_among(
    conn: Connection, settings: Settings, org_id: UUID, emails: Iterable[str]
) -> set[str]:
    """The addresses among `emails` that belong to people this organization has erased,
    in one query (mail ingest checks every participant of a page)."""
    by_hash: dict[str, str] = {}
    for email in emails:
        try:
            by_hash[email_hash(settings, org_id, email)] = email
        except (ValueError, SuppressionKeyMissing):
            continue
    if not by_hash:
        return set()
    cur = await conn.execute(
        "select email_hash from gdpr_suppressions where organization_id = %s"
        " and email_hash = any(%s)",
        (org_id, list(by_hash)),
    )
    return {by_hash[row["email_hash"]] for row in await cur.fetchall()}


async def is_suppressed(conn: Connection, settings: Settings, org_id: UUID, email: str) -> bool:
    """Whether the address belongs to a person this organization has erased. The
    transaction carries the organization (row-level security). A string that is not an
    address is never suppressed."""
    try:
        value = email_hash(settings, org_id, email)
    except (ValueError, SuppressionKeyMissing):
        # Not an address, or no key yet: without the key nothing has been erased here.
        return False
    cur = await conn.execute(
        "select 1 from gdpr_suppressions where organization_id = %s and email_hash = %s",
        (org_id, value),
    )
    return await cur.fetchone() is not None


async def remove_suppression(
    conn: Connection, settings: Settings, ctx: "OrgContext", email: str, reason: str
) -> bool:
    """Lift the suppression of an address (#112): the person came back of their own
    accord ("Personen har själv bett om att bli kund"). Only an organization admin
    (`gdpr.erase`), only with a reason; audited as `gdpr.suppression_removed` with the
    keyed hash, never the address. Returns whether there was one to lift."""
    from crm.audit.service import log_audit

    try:
        value = email_hash(settings, ctx.org.id, email)
    except (ValueError, SuppressionKeyMissing):
        return False
    cur = await conn.execute("select crm_remove_gdpr_suppression(%s) as removed", (value,))
    row = await cur.fetchone()
    if not (row and row["removed"]):
        return False
    await log_audit(
        conn,
        ctx,
        "gdpr.suppression_removed",
        metadata={"email_hash": value, "reason": reason},
    )
    return True
