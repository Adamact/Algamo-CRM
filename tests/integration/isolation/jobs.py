"""`assert_job_isolated()`: a background job run for organization A writes nothing in B.

Jobs of later epics (mail sync, follow-ups, retention) call it in their tests:

    await assert_job_isolated(owner_conn, followups.compute_due, ctx, org_a=f.a, org_b=f.b)

The job runs like the worker runs it: `job(ctx, org_id=str(org_a.org_id), **kwargs)`, where
`ctx["db"]` is a `Database` as crm_app and the job opens `system_tx(db, org_id, ...)`.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from integration.conftest import AppConnection

from .contract import _diff, snapshot
from .fixtures import OrgSide

Job = Callable[..., Awaitable[Any]]


async def assert_job_isolated(
    owner: AppConnection,
    job: Job,
    ctx: dict[str, Any],
    *,
    org_a: OrgSide,
    org_b: OrgSide,
    **kwargs: Any,
) -> Any:
    before = await snapshot(owner, org_b.org_id)
    result = await job(ctx, org_id=str(org_a.org_id), **kwargs)
    after = await snapshot(owner, org_b.org_id)
    changed = _diff(before, after)
    assert not changed, f"a job for {org_a.name} changed {org_b.name}'s {', '.join(changed)}"
    return result
