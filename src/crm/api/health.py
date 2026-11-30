"""Health endpoint: the process is up and the database answers."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from crm import __version__
from crm.core.db import Database, get_db

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(db: Annotated[Database, Depends(get_db)]) -> JSONResponse:
    # Never returns error details; the failure is logged with the request id.
    db_ok = await db.ping()
    body = {
        "status": "ok" if db_ok else "degraded",
        "version": __version__,
        "db": "ok" if db_ok else "error",
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)
