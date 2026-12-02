# Follow-up engine

When an outreach is made and no reply arrives within N working days, a follow-up falls due. Each attempt that is made schedules the next one, up to the organization's maximum; then a final review asks a person to close or continue. A reply closes the sequence. The engine only prepares work for people: it never sends and never schedules a send ([R8](../hard-rules.md#r8-follow-ups-prepare-humans-send)).

Code: `src/crm/follow_ups/engine.py` (#87). No HTTP and no UI: the queue, the actions and manual logging are later issues (#88, #90, #91). Rules and calendar: [working days and follow-up settings](working-days-and-follow-up-settings.md).

## Tables (migration 0047)

**`outreach_events`**: one row per contact an outreach reached or a reply came from.

| Column | |
|:--|:--|
| `contact_id`, `company_id`, `deal_id`, `user_id` | the contact, their company when it happened, the deal, the member who sent or received (composite org foreign keys) |
| `type` | `sent`, `received`, `reply`, `auto_reply`, `bounce` |
| `channel` | `email`, `phone`, `linkedin`, `other` |
| `source` | `graph` (found by mailbox sync), `manual` (entered or marked by a member), `import` |
| `recipient_role` | `to` or `cc`, for `sent` only |
| `occurred_at`, `subject`, `email_message_id`, `email_draft_id`, `external_ref`, `thread_key` | when, and the message it came from |
| `fulfilled_follow_up_id` | the follow-up this outreach answered |
| `voided_at`, `voided_by_user_id`, `void_reason` | undo of a manual entry; a voided event is ignored by the engine and by every metric |
| `follow_up_processed_at` | set once the engine has applied the event |

The table is append-only apart from voiding and the engine's two markers, so it has no `deleted_at`. A call logged by hand is `type = 'sent'`, `channel = 'phone'`, `source = 'manual'`; there are no separate "logged" types. Send and reply detection (#81, #82) write the email rows into this same table.

**`follow_ups`**: `kind` (`no_reply`, `final_review`, `manual`), `attempt_number`, `due_date` / `original_due_date`, `status` (`open`, `done`, `replied`, `skipped`, `cancelled`) with a `resolution`, `owner_user_id`, `trigger_event_id`, `last_signal`, and the snooze fields used by #91. A partial unique index allows one open automatic follow-up per contact. `email_drafts.follow_up_id` says which follow-up a prepared draft answers.

Both tables have row-level security and field history. Subjects and message references of events stay out of the history.

## Entry points

Every function runs in the caller's transaction (`org_tx` or `system_tx` for that organization), takes `org_id`, and raises `NotInOrganization` for an id that is not that organization's.

```python
from crm.follow_ups import engine

# MAIL (#81, #82): insert the outreach_events row, then, in the same transaction:
await engine.apply_outreach_event(conn, org_id, event_id)  # idempotent

# Manual logging (#88):
await engine.record_outreach_sent(
    conn, org_id, contact_id=..., occurred_at=..., actor_user_id=..., channel="phone"
)
await engine.record_reply(conn, org_id, contact_id=..., occurred_at=..., actor_user_id=...)
```

| Function | |
|:--|:--|
| `compute_due_date(occurred_at, attempt, rules, org_calendar)` | pure; the only place a due date is calculated: `first_wait_working_days` (attempt 1) or `next_wait_working_days` working days after the outreach's date in the organization's time zone |
| `close_sequence`, `continue_sequence` | end an open final review, or end it and start the next attempt due today |
| `cancel_for_deal`, `cancel_for_contact` | cancel open automatic follow-ups (`stage_reached`, `do_not_contact`, `cancelled_by_user`); the hooks of #89 call them |
| `void_outreach_event` | undo a `manual` event; a follow-up it started that is still open is cancelled. Synced events cannot be voided (`NotVoidable`) |
| `reassign_contact`, `reassign_follow_ups` | a merge of two contacts (#62), through the merge registry |
| `erase_follow_up_data_for_contact`, `follow_up_data_for_contacts` | permanent erasure (#116) |

## What applying an event does

**Sent** (`type = 'sent'`):

1. A Cc recipient is recorded; nothing else happens.
2. If a reply from the contact (with company scope: from anyone at the same company) is later than this send, nothing is created. This covers sends that are processed late.
3. The contact's open automatic follow-up is closed as `done` / `sent`. The new attempt is the previous one plus 1, or 1.
4. Nothing more if automatic follow-up is off, the contact is marked Kontakta inte or is in the Papperskorg, or the message was sent straight from the mailbox without a CRM draft while the organization's rule is `crm_outreach`.
5. Otherwise a follow-up is created, due by `compute_due_date`. Past the organization's `max_attempts` it is a `final_review`. A due date in the past (a late sync) simply shows as overdue.
6. Owner: the sender or the record's owner first (the organization's `default_owner`; the record's owner is the deal's owner, then the contact's), then the other. A candidate counts only as an active member who can edit; the last resort is the organization's longest-standing admin.

**Reply**: closes as `replied` the open automatic follow-ups whose trigger is not later than the reply, for the contact, or with `reply_scope = 'company'` for every contact now linked to the same company. Manual follow-ups stay. Emits `ReplyReceived`.

**Auto-reply or bounce**: sets `last_signal` and `last_signal_at` on the open follow-up, which stays open. A plain `received` message changes nothing.

## Concurrency

Work on a contact is serialized with `pg_advisory_xact_lock` on a hash of (organization, contact). With company scope the company's lock is taken first, then the contact's, always in that order. Two sends for the same contact applied at the same time therefore give attempts 1 and 2 and one open follow-up; the unique index is the backstop.

## Hooks, handover, merge, erasure

- `crm.follow_ups.events.on_follow_up_changed(hook)`: `hook(conn, org_id, contact_id, deal_id)` after every engine mutation, in the same transaction (#91 keeps "Nästa uppföljning" with it). `on_reply_received(hook)` for notifications (#96).
- The Överlämning (#31) lists and moves a member's **open** follow-ups (`Ownable(handover_condition="status = 'open'")`).
- A merge of contacts moves events and follow-ups to the survivor and keeps the open automatic follow-up that is due first; the other is cancelled and stays cancelled if the merge is undone.
- A permanent erasure deletes the contact's follow-ups and outreach events, and the register extract lists them in `uppfoljning.json` ([gdpr.md](../security/gdpr.md)).
- Follow-ups of a contact or deal in the Papperskorg are not touched; lists hide them and they are back when the record is restored.
