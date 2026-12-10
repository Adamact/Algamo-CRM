"""Svarsfrekvens, Svar per försök and Mediantid till svar (#98), over the funnel's cohort
(crm.dashboard.funnel) with the same filters. Definitions: docs/metrics.md.

Svar per försök: per unit reached by outreach, the sends from its first one up to its
first reply, each bucketed by attempt: the attempt number of the follow-up the send
fulfilled (#87), else the number of earlier sends (the first send is attempt 0,
"Första utskicket"); 3 and more are one bucket. A unit's first reply is attributed to the
latest send before it. Per bucket: the units that got such a send, and those whose first
reply came after one.

Mediantid till svar: working days of the organization's calendar (#86) from the first send
to the first reply, in its time zone: a send on Friday answered on Monday took 1 day.
"""

import statistics

from psycopg import sql
from pydantic import BaseModel

from crm.calendar.dates import to_org_local_date
from crm.dashboard.funnel import MIN_UNITS, Context, analytic, base_query, rate
from crm.tenant.tx import Connection

BUCKETS: tuple[str, ...] = ("first", "follow_up_1", "follow_up_2", "follow_up_3_plus")

# One query, so the cohort (`base`) is computed once: Kontaktade and Svarat; per unit
# reached by outreach that replied, its first send and first reply (two arrays in the same
# order) for the median; and per attempt bucket the units reached and those answered.
_REPLY_RATE = sql.SQL("""
, sends as (
    select u.unit_type, u.unit_id, u.first_reply_at, s.fulfilled_follow_up_id,
           row_number() over (partition by u.unit_type, u.unit_id
                              order by s.occurred_at, s.id) as ordinal,
           count(*) over (partition by u.unit_type, u.unit_id) as sends
      from base u
      join ev s on s.type = 'sent' and s.unit_type = u.unit_type and s.unit_id = u.unit_id
           and s.occurred_at >= u.since
           and (u.first_reply_at is null or s.occurred_at < u.first_reply_at)
     where not u.inbound
),
per_bucket as (
    select s.unit_type, s.unit_id,
           least(coalesce(f.attempt_number, s.ordinal - 1), 3) as bucket,
           -- The latest send before the first reply gets the reply.
           bool_or(s.ordinal = s.sends and s.first_reply_at is not null) as answered
      from sends s
      left join follow_ups f on f.organization_id = %(org)s
           and f.id = s.fulfilled_follow_up_id
     group by 1, 2, 3
),
buckets as (
    select bucket, count(*) as reached, count(*) filter (where answered) as replied
      from per_bucket
     group by bucket
)
select (select count(*) from base) as contacted,
       (select count(*) from base where first_reply_at is not null or rank >= 1) as replied,
       (select array_agg(since order by unit_type, unit_id) from base
         where not inbound and first_reply_at is not null) as sent_at,
       (select array_agg(first_reply_at order by unit_type, unit_id) from base
         where not inbound and first_reply_at is not null) as reply_at,
       (select coalesce(jsonb_agg(jsonb_build_array(bucket, reached, replied)), '[]')
          from buckets) as buckets
""")


class AttemptBucket(BaseModel):
    key: str
    # Units that got a send of this attempt before their first reply (or at all).
    reached: int
    # Units whose first reply came after a send of this attempt.
    replied: int
    rate: float | None


class ReplyRate(BaseModel):
    contacted: int
    replied: int
    min_units: int
    enough_data: bool
    reply_rate: float | None
    attempts: list[AttemptBucket]
    # Working days from the first send to the first reply; None without replies.
    median_working_days: float | None
    # How many replies the median is over.
    replies_measured: int


async def reply_rate(conn: Connection, fc: Context) -> ReplyRate:
    async with analytic(conn):
        cur = await conn.execute(
            sql.SQL("{} {}").format(base_query(fc.options), _REPLY_RATE), fc.params
        )
        totals = await cur.fetchone()
    assert totals is not None  # noqa: S101 - an aggregate always returns a row
    contacted, replied = int(totals["contacted"]), int(totals["replied"])
    by_bucket = {
        int(bucket): (int(reached), int(got)) for bucket, reached, got in totals["buckets"]
    }
    attempts = []
    for index, key in enumerate(BUCKETS):
        reached, got = by_bucket.get(index, (0, 0))
        attempts.append(
            AttemptBucket(key=key, reached=reached, replied=got, rate=rate(got, reached))
        )

    zone = fc.filters.timezone
    calendar = fc.filters.calendar
    days = calendar.working_days_between_each(
        [
            (to_org_local_date(sent, zone), to_org_local_date(answered, zone))
            for sent, answered in zip(
                totals["sent_at"] or [], totals["reply_at"] or [], strict=True
            )
        ]
    )
    return ReplyRate(
        contacted=contacted,
        replied=replied,
        min_units=MIN_UNITS,
        enough_data=contacted >= MIN_UNITS,
        reply_rate=rate(replied, contacted),
        attempts=attempts,
        median_working_days=float(statistics.median(days)) if days else None,
        replies_measured=len(days),
    )
