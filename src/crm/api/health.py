"""Health endpoint: the process is up, the database answers, and the worker heartbeat."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from crm import __version__
from crm.core.db import Database, get_db
from crm.worker.queue import JobQueue, get_queue

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(
    db: Annotated[Database, Depends(get_db)],
    queue: Annotated[JobQueue, Depends(get_queue)],
) -> JSONResponse:
    # Never returns error details; the failure is logged with the request id.
    db_ok = await db.ping()
    body = {
        "status": "ok" if db_ok else "degraded",
        "version": __version__,
        "db": "ok" if db_ok else "error",
        # Informational only: the API stays usable while the worker is down, so the worker
        # state never changes the HTTP status.
        "worker": await queue.worker_status(),
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)
