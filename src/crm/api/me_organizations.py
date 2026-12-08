"""`GET /api/me/organizations`: the caller's memberships, for the start-page redirect and
the organization switcher (#23)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.platform_admin import is_platform_admin
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.tenant.support_access import support_orgs
from crm.tenant.tx import user_tx

router = APIRouter(prefix="/me", tags=["tenancy"])

_MEMBERSHIPS = """
select o.id, o.name, o.slug, m.role, m.status
from memberships m
join organizations o on o.id = m.organization_id
where m.user_id = %s and o.archived_at is null
order by o.name, o.slug
"""


@router.get("/organizations")
async def my_organizations(
    user: Annotated[CurrentUser, Depends(require_user)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> dict[str, object]:
    # RLS (only app.user_id set) and the explicit user filter both limit this to the
    # caller's own memberships.
    async with user_tx(db, user.id) as conn:
        cur = await conn.execute(_MEMBERSHIPS, (user.id,))
        rows = await cur.fetchall()
        cur = await conn.execute(
            "select last_active_organization_id from users where id = %s", (user.id,)
        )
        me = await cur.fetchone()
    last_active = me["last_active_organization_id"] if me else None
    # The switcher's "Supportåtkomst" group (#33): organizations whose owner granted the
    # platform admin temporary access.
    support = await support_orgs(db, user.id) if is_platform_admin(user.id, settings) else []
    return {
        "organizations": [
            {
                "id": str(row["id"]),
                "name": row["name"],
                "slug": row["slug"],
                "role": row["role"],
                "status": row["status"],
            }
            for row in rows
        ],
        "last_active_organization_id": str(last_active) if last_active else None,
        "support": [
            {
                "id": str(row["id"]),
                "name": row["name"],
                "slug": row["slug"],
                "level": row["level"],
                "expires_at": row["expires_at"].isoformat(),
            }
            for row in support
        ],
    }
