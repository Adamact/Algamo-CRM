"""Platform notices the signed-in user has dismissed (#114), such as the sub-processor
change banner.

    GET  /api/me/notices                   the keys this user has dismissed
    POST /api/me/notices/{key}/dismiss     dismiss one (idempotent, 204)

User-scoped, not organization-scoped: one user's dismissal never hides a notice from
another user (RLS on user_notice_dismissals is `user_id = app.user_id`). A key names the
notice and its version (`subprocessors:1.0`), so a new change shows a new banner.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Response

from crm.auth.deps import CurrentUser, require_user
from crm.core.db import Database, get_db
from crm.tenant.tx import user_tx

router = APIRouter(prefix="/me/notices", tags=["me"])

User = Annotated[CurrentUser, Depends(require_user)]
Db = Annotated[Database, Depends(get_db)]
# The table's check constraint, so a bad key is a 422 and never a database error.
NoticeKey = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9._:-]{0,99}$")]


@router.get("")
async def list_dismissed(current: User, db: Db) -> dict[str, Any]:
    async with user_tx(db, current.id) as conn:
        cur = await conn.execute(
            "select notice_key from user_notice_dismissals where user_id = %s order by notice_key",
            (current.id,),
        )
        rows = await cur.fetchall()
    return {"dismissed": [row["notice_key"] for row in rows]}


@router.post("/{key}/dismiss", status_code=204)
async def dismiss(key: NoticeKey, current: User, db: Db) -> Response:
    async with user_tx(db, current.id) as conn:
        await conn.execute(
            "insert into user_notice_dismissals (user_id, notice_key) values (%s, %s)"
            " on conflict do nothing",
            (current.id, key),
        )
    return Response(status_code=204)
