"""The signed-in user's own sessions (#107): Inställningar → Säkerhet.

GET    /api/me/sessions                  active sessions, the current one marked
DELETE /api/me/sessions/{session_id}     end one of them (404 for anyone else's)
POST   /api/me/sessions/revoke-others    end every session except this one

User-scoped, not organization-scoped: nobody, not even an organization's admin, can list
or end another user's sessions here. The operator ends a compromised account's sessions
with `crm user-revoke-sessions`.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from crm.audit.service import log_platform_audit
from crm.auth import sessions
from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError

router = APIRouter(prefix="/me/sessions", tags=["me"])

User = Annotated[CurrentUser, Depends(require_user)]
Db = Annotated[Database, Depends(get_db)]


@router.get("")
async def list_sessions(current: User, db: Db) -> dict[str, Any]:
    async with db.transaction() as conn:
        active = await sessions.list_active_sessions(conn, current.id)
    return {
        "sessions": [
            {
                "id": str(session.id),
                "auth_method": session.auth_method,
                "user_agent": session.user_agent,
                "created_at": session.created_at.isoformat(),
                "last_seen_at": session.last_seen_at.isoformat(),
                "current": session.id == current.session_id,
            }
            for session in active
        ]
    }


@router.delete("/{session_id}", status_code=204)
async def revoke(
    session_id: UUID,
    current: User,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> Response:
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select id from user_sessions where id = %s and user_id = %s and revoked_at is null",
            (session_id, current.id),
        )
        if await cur.fetchone() is None:
            raise ApiError(404, "not_found")
        await sessions.revoke_session(conn, session_id, "self")
        await log_platform_audit(
            conn,
            "auth.session_revoked",
            actor_user_id=current.id,
            metadata={"user_id": str(current.id), "count": 1},
        )
    response = Response(status_code=204)
    if session_id == current.session_id:
        sessions.clear_session_cookie(response, settings)
    return response


@router.post("/revoke-others")
async def revoke_others(current: User, db: Db) -> dict[str, int]:
    async with db.transaction() as conn:
        count = await sessions.revoke_user_sessions(
            conn, current.id, "self_others", keep=current.session_id
        )
        await log_platform_audit(
            conn,
            "auth.sessions_revoked_others",
            actor_user_id=current.id,
            metadata={"user_id": str(current.id), "count": count},
        )
    return {"revoked": count}
