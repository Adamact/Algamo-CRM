"""`POST /api/auth/password-reset/{token}` (public, rate limited): set a new password with
an admin-made reset link (#25). The CRM never emails reset links (R1)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from crm.auth import password_reset, passwords
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.tenant.invite_rate_limit import rate_limited

router = APIRouter(
    prefix="/auth/password-reset",
    tags=["auth"],
    dependencies=[Depends(rate_limited("password_reset"))],
)


class ResetBody(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


@router.post("/{token}", status_code=204)
async def reset(token: str, body: ResetBody, db: Annotated[Database, Depends(get_db)]) -> Response:
    try:
        async with db.transaction() as conn:
            await password_reset.reset_password(conn, token, body.password)
    except passwords.PasswordPolicyError as error:
        raise ApiError(422, error.code) from None
    return Response(status_code=204)
