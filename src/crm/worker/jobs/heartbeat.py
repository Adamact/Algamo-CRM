"""`heartbeat`: proves the worker is alive. `/api/health` reads the key it writes."""

from arq.cron import cron

from crm.core import clock
from crm.worker.job import JobContext, job
from crm.worker.keys import HEARTBEAT_KEY

HEARTBEAT_TTL_SECONDS = 600
# Tests point the job (and the API's JobQueue) at their own key.
HEARTBEAT_KEY_CTX_KEY = "heartbeat_key"


@job()
async def heartbeat(ctx: JobContext) -> None:
    key = ctx.get(HEARTBEAT_KEY_CTX_KEY, HEARTBEAT_KEY)
    await ctx["redis"].set(key, f"{clock.now().timestamp():.3f}", ex=HEARTBEAT_TTL_SECONDS)


functions = [heartbeat]
cron_jobs = [cron(heartbeat, name="cron:heartbeat", second=0, run_at_startup=True)]
