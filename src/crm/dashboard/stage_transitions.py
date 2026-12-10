"""The stage transition log (#98): every stage a deal has ever entered.

Live rows are written by the trigger `deals_log_stage_transition` (migration 0059) in the
same transaction as the stage change. `crm backfill-stage-transitions [--org ID]` builds
the rows of changes from before the log, from the deals' field history (#18):

- a `created` event of a deal: a transition from no stage to the stage it was created in;
- an `updated` event of its `stage_id`: a transition from the old to the new stage.

Each with the event's time and actor, which are the trigger's too (both are the
transaction's `now()` and `app.user_id`). A transition already in the log (same deal,
target stage and time) is skipped, so the backfill is idempotent and a deal changed both
before and after the log started gets exactly one row per change.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from crm.core.db import Database
from crm.tenant.tx import Connection, system_tx

# The transitions the field history describes, for the organization of the transaction.
# The joins keep only deals and stages that exist (the foreign keys of the log).
_FROM_HISTORY = """
    with h as (
        select e.entity_id as deal_id,
               case when e.action = 'updated' then (e.old_value #>> '{}')::uuid end
                   as from_stage_id,
               case when e.action = 'created' then (e.new_value ->> 'stage_id')::uuid
                    else (e.new_value #>> '{}')::uuid end as to_stage_id,
               e.occurred_at as changed_at,
               e.actor_user_id as changed_by_user_id
          from record_events e
         where e.organization_id = current_setting('app.org_id')::uuid
           and e.entity_type = 'deal'
           and ((e.action = 'created' and e.new_value ? 'stage_id')
                or (e.action = 'updated' and e.field = 'stage_id'))
    )
    select h.deal_id, h.from_stage_id, h.to_stage_id, h.changed_at, h.changed_by_user_id
      from h
      join deals d on d.organization_id = current_setting('app.org_id')::uuid
           and d.id = h.deal_id
      join pipeline_stages t on t.organization_id = d.organization_id and t.id = h.to_stage_id
      left join pipeline_stages f on f.organization_id = d.organization_id
           and f.id = h.from_stage_id
     where h.to_stage_id is not null
       and (h.from_stage_id is null or f.id is not null)
"""

_INSERT_MISSING = f"""
    insert into deal_stage_transitions
        (organization_id, deal_id, from_stage_id, to_stage_id, changed_at, changed_by_user_id)
    select current_setting('app.org_id')::uuid, x.deal_id, x.from_stage_id, x.to_stage_id,
           x.changed_at, x.changed_by_user_id
      from ({_FROM_HISTORY}) x
     where not exists (
        select 1 from deal_stage_transitions t
         where t.organization_id = current_setting('app.org_id')::uuid
           and t.deal_id = x.deal_id and t.to_stage_id = x.to_stage_id
           and t.changed_at = x.changed_at
     )
"""  # noqa: S608 - constant SQL


@dataclass(frozen=True)
class Transition:
    deal_id: UUID
    from_stage_id: UUID | None
    to_stage_id: UUID
    changed_at: datetime
    changed_by_user_id: UUID | None


async def transitions_from_history(conn: Connection) -> list[Transition]:
    """What the field history says, for the organization of the transaction."""
    cur = await conn.execute(_FROM_HISTORY + " order by h.changed_at, h.deal_id")
    return [Transition(**row) for row in await cur.fetchall()]


async def logged_transitions(conn: Connection) -> list[Transition]:
    cur = await conn.execute(
        "select deal_id, from_stage_id, to_stage_id, changed_at, changed_by_user_id"
        "  from deal_stage_transitions"
        " where organization_id = current_setting('app.org_id')::uuid"
        " order by changed_at, deal_id"
    )
    return [Transition(**row) for row in await cur.fetchall()]


async def backfill_org(conn: Connection) -> int:
    """Insert the transitions the history has and the log lacks; returns how many."""
    cur = await conn.execute(_INSERT_MISSING)
    return cur.rowcount


async def organizations(db: Database) -> list[UUID]:
    """Every organization that is not archived."""
    async with db.transaction() as conn:
        cur = await conn.execute("select crm_follow_up_job_orgs() as id")
        return [row["id"] for row in await cur.fetchall()]


async def backfill(db: Database, org_ids: list[UUID]) -> dict[UUID, int]:
    """One transaction per organization, as the system."""
    added: dict[UUID, int] = {}
    for org_id in org_ids:
        async with system_tx(db, org_id, source="migration") as conn:
            added[org_id] = await backfill_org(conn)
    return added
