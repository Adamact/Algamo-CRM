"""`import_commit` (#60): "Starta import", enqueued by `POST /imports/{batch_id}/commit`
with the job id `import-commit:{batch_id}` (arq enqueues it once per id).

The job runs `crm.imports.commit.run_chunk` until the batch is done: each chunk is one
transaction under the batch's advisory lock, so a restarted worker, a retry or a second
worker continues where the last committed chunk ended and never applies a row twice. An
unexpected error is retried by arq; a batch that can no longer go on (the importer left
the organization) ends `failed`. Logs carry the batch id and counts, never row values.
"""

import logging
from typing import Any
from uuid import UUID

from crm.imports import commit
from crm.worker.job import JobContext, job

logger = logging.getLogger(__name__)


@job(org_scoped=True, max_tries=5, timeout_seconds=3600)
async def import_commit(ctx: JobContext, *, org_id: str, batch_id: str) -> dict[str, Any]:
    organization, batch = UUID(org_id), UUID(batch_id)
    chunks = committed = failed = 0
    try:
        while True:
            result = await commit.run_chunk(ctx["db"], organization, batch)
            committed += result.committed
            failed += result.failed
            if not result.more:
                break
            chunks += 1
    except commit.ImportStopped as stopped:
        await commit.fail(ctx["db"], organization, batch, stopped.code)
        logger.warning("import stopped", extra={"batch_id": batch_id, "code": stopped.code})
        return {"stopped": stopped.code}
    logger.info(
        "import finished",
        extra={"batch_id": batch_id, "chunks": chunks, "committed": committed, "failed": failed},
    )
    return {"chunks": chunks, "committed": committed, "failed": failed}


functions = [import_commit]
