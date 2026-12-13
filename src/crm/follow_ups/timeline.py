"""Follow-ups and logged outreach on record timelines (#88): timeline kind `follow_up`.

Shown on the contact, on the deal the outreach or follow-up names, and on the contact's
company. Read at request time from `outreach_events` and `follow_ups`; nothing is copied
per record and no finished sentence is stored: the frontend renders `payload.event` with
its parameters through i18n.

| `event` | when | parameters |
|:--|:--|:--|
| `outreach_logged`, `reply_logged` | logged by hand by a member | `channel`, `subject`, `voided` |
| `auto_reply`, `bounce` | a signal arrived without a stored message (#80 shows the others) | |
| `voided` | a manual entry was undone | `voided_type`, `reason` |
| `scheduled` | a follow-up was created | `attempt`, `due_date` |
| `next_date_set` | a member set Nästa uppföljning: created a manual follow-up (#93) | `due_date` |
| `final_review` | the attempts are used up | `attempts` (how many were made) |
| `closed` | a follow-up ended other than by the next send | `resolution`, `reason`, `stage`¹ |
| `snoozed` | a member moved the due date (#91) | `attempt`, `due_date` |
| `reassigned` | a member handed it to another member (#91) | `to_name` |
| `reopened` | an action was undone and the follow-up is open again (#91) | `attempt` |
| `draft_opened` | a draft was prepared for it (#92) | `attempt`, `draft_id`, `open_method` |

¹ Plus `stage_system_key` for a system-defined stage, named in the reader's language (#134).

Email sends and replies found in a mailbox are rendered by MAIL (#80), not here. A
follow-up closed as `sent` has no entry of its own: the send that closed it has.
`draft_opened` ("Kim öppnade ett utkast för uppföljning 2") is one entry per prepared
draft (`email_drafts.follow_up_id`) that was created; it never says "skickade" (R1).
"""

from typing import Any

from psycopg import sql

from crm.timeline.sources import SourceQuery, TimelineItem, register_timeline_source

KIND = "follow_up"
_COLUMNS = {"person": "contact_id", "company": "company_id", "deal": "deal_id"}

# Ids of derived entries are hashed from the row's id, so each stays distinct and stable.
_ENTRIES = sql.SQL("""
select * from (
    select e.id as item_id,
           case when e.type = 'sent' then 'outreach_logged' else 'reply_logged' end as event,
           e.occurred_at as at, e.created_by_user_id as actor,
           jsonb_build_object('event_id', e.id, 'channel', e.channel, 'subject', e.subject,
                              'voided', e.voided_at is not null) as params,
           e.contact_id, e.company_id, e.deal_id
      from outreach_events e
     where e.organization_id = %(org)s and e.source = 'manual' and e.type in ('sent', 'reply')
    union all
    select e.id, e.type, e.occurred_at, null::uuid,
           jsonb_build_object('event_id', e.id), e.contact_id, e.company_id, e.deal_id
      from outreach_events e
     where e.organization_id = %(org)s and e.type in ('auto_reply', 'bounce')
       and e.voided_at is null
       -- A signal found in a mailbox is shown with its message (crm.mail.timeline, #80).
       and e.email_message_id is null
    union all
    select md5(e.id::text || ':voided')::uuid, 'voided', e.voided_at, e.voided_by_user_id,
           jsonb_build_object('event_id', e.id, 'voided_type', e.type, 'channel', e.channel,
                              'reason', e.void_reason),
           e.contact_id, e.company_id, e.deal_id
      from outreach_events e
     where e.organization_id = %(org)s and e.voided_at is not null
    union all
    select f.id,
           case when f.kind = 'final_review' then 'final_review'
                -- "Adam satte nästa uppföljning till fre 15 jan" (#93).
                when f.kind = 'manual' and f.created_by_user_id is not null
                then 'next_date_set'
                else 'scheduled' end,
           f.created_at, f.created_by_user_id,
           jsonb_build_object('follow_up_id', f.id, 'kind', f.kind,
                              'attempt', f.attempt_number,
                              'attempts', greatest(coalesce(f.attempt_number, 1) - 1, 0),
                              'due_date', f.original_due_date,
                              'quote_valid_until', f.quote_valid_until),
           f.contact_id, f.company_id, f.deal_id
      from follow_ups f
     where f.organization_id = %(org)s and f.deleted_at is null
    union all
    select md5(f.id::text || ':closed')::uuid, 'closed', f.completed_at,
           f.completed_by_user_id,
           jsonb_build_object('follow_up_id', f.id, 'kind', f.kind,
                              'attempt', f.attempt_number, 'resolution', f.resolution,
                              'reason', f.resolution_note, 'stage', stage.name,
                              'stage_system_key', stage.system_key),
           f.contact_id, f.company_id, f.deal_id
      from follow_ups f
      -- The stage a deal moved to when it stopped the follow-up (#89): the deal's stage
      -- change in the same transaction as the cancellation.
      left join lateral (
          select ps.name, ps.system_key
            from record_events c
            join record_events d on d.organization_id = c.organization_id
             and d.tx_id = c.tx_id and d.entity_type = 'deal' and d.field = 'stage_id'
             and (d.entity_id = f.deal_id or d.entity_id = (
                 select t.deal_id from outreach_events t
                  where t.organization_id = f.organization_id and t.id = f.trigger_event_id))
            join pipeline_stages ps on ps.organization_id = d.organization_id
             and ps.id = (d.new_value #>> array[]::text[])::uuid
           where f.resolution = 'stage_reached'
             and c.organization_id = f.organization_id and c.entity_type = 'follow_up'
             and c.entity_id = f.id and c.field = 'resolution'
           order by c.occurred_at desc
           limit 1
      ) stage on true
     where f.organization_id = %(org)s and f.deleted_at is null
       and f.completed_at is not null and f.resolution <> 'sent'
    union all
    -- What members did with a follow-up (#91), read from its field history: a moved due
    -- date, a new owner, and an undo that opened it again.
    select r.id,
           case r.field when 'due_date' then 'snoozed' when 'owner_user_id' then 'reassigned'
                else 'reopened' end,
           r.occurred_at, r.actor_user_id,
           jsonb_build_object('follow_up_id', f.id, 'kind', f.kind,
                              'attempt', f.attempt_number,
                              'due_date', case when r.field = 'due_date' then r.new_value end,
                              'to_name', (select u.display_name from users u
                                           where r.field = 'owner_user_id'
                                             and u.id::text = r.new_value #>> '{{}}')),
           f.contact_id, f.company_id, f.deal_id
      from record_events r
      join follow_ups f on f.organization_id = r.organization_id and f.id = r.entity_id
     where r.organization_id = %(org)s and r.entity_type = 'follow_up'
       and r.action = 'updated' and r.actor_type = 'user' and f.deleted_at is null
       and (r.field in ('due_date', 'owner_user_id')
            or (r.field = 'status' and r.new_value #>> '{{}}' = 'open'))
    union all
    -- A draft prepared for the follow-up (#92): the member who opened it, never a send.
    select md5(d.id::text || ':draft_opened')::uuid, 'draft_opened', d.created_at, d.user_id,
           jsonb_build_object('follow_up_id', f.id, 'kind', f.kind,
                              'attempt', f.attempt_number, 'draft_id', d.id,
                              'open_method', d.open_method),
           d.contact_id, d.company_id, d.deal_id
      from email_drafts d
      join follow_ups f on f.organization_id = d.organization_id and f.id = d.follow_up_id
     where d.organization_id = %(org)s and d.follow_up_id is not null
       and d.deleted_at is null and f.deleted_at is null
       and d.status not in ('pending', 'failed')
) entry
where entry.{column} = %(record)s
""")


async def load_follow_up_entries(query: SourceQuery) -> list[TimelineItem]:
    column = _COLUMNS.get(query.entity_type)
    if column is None:
        return []
    params: dict[str, Any] = {
        "org": query.organization_id,
        "record": query.entity_id,
        "limit": query.limit,
    }
    statement = _ENTRIES.format(column=sql.Identifier(column))
    if query.before is not None:
        statement += sql.SQL(" and (entry.at, entry.item_id) < (%(before_at)s, %(before_id)s)")
        params["before_at"], params["before_id"] = query.before
    statement += sql.SQL(" order by entry.at desc, entry.item_id desc limit %(limit)s")
    cur = await query.conn.execute(statement, params)
    return [
        TimelineItem(
            kind=KIND,
            id=row["item_id"],
            occurred_at=row["at"],
            actor_type="user" if row["actor"] else "system",
            actor_user_id=row["actor"],
            source="ui" if row["actor"] else "system",
            payload={"event": row["event"], **row["params"]},
        )
        for row in await cur.fetchall()
    ]


register_timeline_source(KIND, load_follow_up_entries)
