"""The daily sweep of stored files (#122): deletes files in CRM_FILES_DIR whose
`attachments` row is gone (a GDPR erasure, an offboarded organization's purge, an upload
that rolled back) and stale temporary files. The file of an erased row is unreadable from
the erasure's commit on (its key was in the row); this removes the ciphertext too."""

from typing import Any

from arq.cron import cron

from crm.attachments.service import sweep_files
from crm.core.config import get_settings
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(max_tries=3, timeout_seconds=1800)
@job_heartbeat("attachment_sweep", expected_interval_minutes=24 * 60)
async def attachment_sweep(ctx: JobContext) -> dict[str, Any]:
    result = await sweep_files(ctx["db"], get_settings())
    return {
        "organizations": result.organizations,
        "deleted": result.deleted,
        "kept": result.kept,
    }


functions = [attachment_sweep]
cron_jobs = [cron(attachment_sweep, name="cron:attachment_sweep", hour=4, minute=20, second=0)]
