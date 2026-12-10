"""`import_undo` (#61): "Ångra import", enqueued by `POST /imports/{batch_id}/undo` with
the job id `import-undo:{batch_id}`. Runs `crm.imports.undo.run_chunk` until the batch is
`undone`; each chunk is one transaction under the batch's advisory lock and advances the
undo's cursor, so a retry continues where the last chunk ended. Logs carry the batch id
and counts, never a value."""

import logging
from typing import Any
from uuid import UUID

from crm.imports import undo
from crm.imports.commit import ImportStopped
from crm.worker.job import JobContext, job

logger = logging.getLogger(__name__)


@job(org_scoped=True, max_tries=5, timeout_seconds=3600)
async def import_undo(ctx: JobContext, *, org_id: str, batch_id: str) -> dict[str, Any]:
    organization, batch = UUID(org_id), UUID(batch_id)
    chunks = rows = 0
    try:
        while True:
            result = await undo.run_chunk(ctx["db"], organization, batch)
            if not result.more:
                break
            chunks += 1
            rows += result.done
    except ImportStopped as stopped:
        await undo.fail(ctx["db"], organization, batch, stopped.code)
        logger.warning("import undo stopped", extra={"batch_id": batch_id, "code": stopped.code})
        return {"stopped": stopped.code}
    logger.info("import undone", extra={"batch_id": batch_id, "chunks": chunks, "rows": rows})
    return {"chunks": chunks, "rows": rows}


functions = [import_undo]
