"""Redis key names. Every key the CRM writes starts with `crm:`.

The CRM shares the Redis server with Attestro, so its keys must never collide with another
app's. arq hardcodes `arq:` key prefixes as module globals; `apply_key_prefix()` rewrites
them to `crm:arq:` in every arq module that imported them. It runs when `crm.worker` is
imported, before any arq connection exists. `tests/unit/test_worker_registry.py` fails if an
arq upgrade adds a module or constant this patch misses, and an integration test scans
Redis for keys outside `crm:`.

arq also binds `default_queue_name` as a default *argument*, which no patch can change, so
the CRM always passes `queue_name` / `default_queue_name` explicitly.
"""

import arq.connections
import arq.constants
import arq.jobs
import arq.worker

KEY_PREFIX = "crm:"
ARQ_KEY_PREFIX = "crm:arq:"
QUEUE_NAME = "crm:queue"
HEARTBEAT_KEY = "crm:worker:heartbeat"

# arq constant name -> CRM value.
ARQ_KEY_CONSTANTS: dict[str, str] = {
    "default_queue_name": QUEUE_NAME,
    "job_key_prefix": f"{ARQ_KEY_PREFIX}job:",
    "in_progress_key_prefix": f"{ARQ_KEY_PREFIX}in-progress:",
    "result_key_prefix": f"{ARQ_KEY_PREFIX}result:",
    "retry_key_prefix": f"{ARQ_KEY_PREFIX}retry:",
    "abort_jobs_ss": f"{ARQ_KEY_PREFIX}abort",
}

ARQ_MODULES = (arq.constants, arq.connections, arq.jobs, arq.worker)


def apply_key_prefix() -> None:
    """Point arq's key constants at `crm:arq:` (idempotent)."""
    for module in ARQ_MODULES:
        for name, value in ARQ_KEY_CONSTANTS.items():
            if hasattr(module, name):
                setattr(module, name, value)
