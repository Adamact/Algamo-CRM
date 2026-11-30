"""`GET /api/me/organizations`: the caller's memberships, for the start-page redirect and
the organization switcher (#23)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from crm.auth.deps import CurrentUser, require_user
from crm.core.db import Database, get_db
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
    }
