"""Health endpoint (#4, #14, #105): the process is up, the database and Redis answer, and
the worker heartbeat. Public and cheap: no counts, no organization, user or record data.

- 200 `ok`: database and Redis are up.
- 200 `degraded`: Redis is down (jobs wait, the app works).
- 503: the database is down.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from crm import __version__
from crm.core.db import Database, get_db
from crm.security.ratelimit import rate_limit
from crm.worker.queue import JobQueue, get_queue

router = APIRouter(tags=["health"], dependencies=[Depends(rate_limit("health"))])


@router.get("/health")
async def health(
    db: Annotated[Database, Depends(get_db)],
    queue: Annotated[JobQueue, Depends(get_queue)],
) -> JSONResponse:
    # Never returns error details; the failure is logged with the request id.
    db_ok = await db.ping()
    redis_ok = await queue.ping()
    body = {
        "status": "ok" if db_ok and redis_ok else "degraded",
        "version": __version__,
        "db": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "error",
        # Informational only: the API stays usable while the worker is down, so the worker
        # state never changes the HTTP status.
        "worker": await queue.worker_status(),
    }
    return JSONResponse(
        body, status_code=200 if db_ok else 503, headers={"Cache-Control": "no-store"}
    )
