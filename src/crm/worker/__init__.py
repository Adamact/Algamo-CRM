"""Background worker (arq + Redis). See docs/background-jobs.md.

Importing this package rewrites arq's Redis key prefixes to `crm:` before anything else in
the CRM touches arq.
"""

from crm.worker.keys import apply_key_prefix

apply_key_prefix()
