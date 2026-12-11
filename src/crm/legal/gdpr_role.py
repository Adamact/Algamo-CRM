"""An organization's GDPR role (#114).

- `customer_controller` (the default): the organization controls its own contacts and
  Älgamo Software AB is its processor, so an org admin accepts the DPA in the app.
- `controller_self`: Älgamo's own organization, where Älgamo Software AB is itself the
  controller and there is nothing to accept.

Only the operator changes it, with `crm org-set-gdpr-role <org_id> <role>`: a deployment
step for Älgamo's organization, never seed data. The change is in the organization's
field history (organizations is history-tracked) and writes `org.gdpr_role_changed`.
"""

from typing import Literal, get_args
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core.db import Database
from crm.tenant.tx import Connection, system_tx

GdprRole = Literal["controller_self", "customer_controller"]
GDPR_ROLES: tuple[str, ...] = get_args(GdprRole)


class GdprRoleError(Exception):
    """Refused; the message is for the operator."""


async def gdpr_role(conn: Connection, org_id: UUID) -> GdprRole:
    cur = await conn.execute("select gdpr_role from organizations where id = %s", (org_id,))
    row = await cur.fetchone()
    if row is None:
        raise GdprRoleError("No such organization.")
    current: GdprRole = row["gdpr_role"]
    return current


async def set_gdpr_role(db: Database, org_id: UUID, new: str, *, operator: str) -> str:
    """Set the role; returns the previous one. Unchanged roles write nothing."""
    if new not in GDPR_ROLES:
        raise GdprRoleError(f"Unknown role {new!r}; expected one of {', '.join(GDPR_ROLES)}.")
    async with system_tx(db, org_id) as conn:
        cur = await conn.execute(
            "select gdpr_role from organizations where id = %s for update", (org_id,)
        )
        row = await cur.fetchone()
        if row is None:
            raise GdprRoleError("No such organization.")
        old: str = row["gdpr_role"]
        if old == new:
            return old
        await conn.execute(
            "update organizations set gdpr_role = %s, updated_by_user_id = null where id = %s",
            (new, org_id),
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="org.gdpr_role_changed",
            target=("organization", org_id),
            metadata={"old": old, "new": new, "operator": operator[:100]},
        )
    return old
