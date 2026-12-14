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
3. The contact's open automatic follow-up is closed as `done` / `sent`. The new attempt is the previous one plus 1, or 1. The follow-up the event names in `fulfilled_follow_up_id` (a draft prepared for it, #92), if still open, is closed the same way, manual ones included.
4. Nothing more if automatic follow-up is off, the contact is marked Kontakta inte or is in the Papperskorg, or the message was sent straight from the mailbox without a CRM draft while the organization's rule is `crm_outreach`.
5. Otherwise a follow-up is created, due by `compute_due_date`. Past the organization's `max_attempts` it is a `final_review`. A due date in the past (a late sync) simply shows as overdue.
6. Owner: the sender or the record's owner first (the organization's `default_owner`; the record's owner is the deal's owner, then the contact's), then the other. A candidate counts only as an active member who can edit; the last resort is the organization's longest-standing admin.

**Reply**: closes as `replied` the open automatic follow-ups whose trigger is not later than the reply, for the contact, or with `reply_scope = 'company'` for every contact now linked to the same company. Manual follow-ups stay. Emits `ReplyReceived`.

**Auto-reply or bounce**: sets `last_signal` and `last_signal_at` on the open follow-up, which stays open. A plain `received` message changes nothing.

## Concurrency

Work on a contact is serialized with `pg_advisory_xact_lock` on a hash of (organization, contact). With company scope the company's lock is taken first, then the contact's, always in that order. Two sends for the same contact applied at the same time therefore give attempts 1 and 2 and one open follow-up; the unique index is the backstop.

## Hooks, handover, merge, erasure

- `crm.follow_ups.hooks` (#89): a deal that moves to one of the organization's stop stages (#86) or to a won or lost stage cancels its open automatic follow-ups (`cancel_for_deal`, `stage_reached`), in the move's transaction through `crm.kunder.deals.on_deal_stage_changed`; moving it back reopens nothing. Marking a contact Kontakta inte (`crm.privacy.contacts`) calls `contact_marked_do_not_contact` (`cancel_for_contact`, `do_not_contact`); other paths that set the flag call it too. The timeline's `closed` entry carries `stage`, the deal's new stage, read from the stage change in the same transaction: "Uppföljning avslutad: affären flyttades till Möte bokat".
- `crm.follow_ups.events.on_follow_up_changed(hook)`: `hook(conn, org_id, contact_id, deal_id)` after every engine mutation, in the same transaction. `on_reply_received(hook)` for notifications (#96).
- The Överlämning (#31) lists and moves a member's **open** follow-ups (`Ownable(handover_condition="status = 'open'")`).
- A merge of contacts moves events and follow-ups to the survivor and keeps the open automatic follow-up that is due first; the other is cancelled and stays cancelled if the merge is undone.
- A permanent erasure deletes the contact's follow-ups and outreach events, and the register extract lists them in `uppfoljning.json` ([gdpr.md](../security/gdpr.md)).
- Follow-ups of a contact or deal in the Papperskorg are not touched; lists hide them and they are back when the record is restored.

## Logging by hand, the timeline and the due-date job (#88)

Members without a connected mailbox, and anyone who phones or writes on LinkedIn, log what they did themselves:

| Endpoint (under `/api/o/{org_slug}`, `records.write`) | |
|:--|:--|
| `POST /people/{person_id}/outreach-log` | `{date?, channel, deal_id?, subject?}` → `record_outreach_sent` |
| `POST /deals/{deal_id}/outreach-log` | `{date?, channel, contact_id, subject?}` |
| `POST /people/{person_id}/reply-log` | `{date?, channel, deal_id?}` → `record_reply` |

`date` is the organization's local date; today is stamped with the current time, an earlier day with noon, and a future day is refused (`422 invalid_field`, field `date`). A record of another organization or in the Papperskorg is `404`. The response names the follow-up the outreach started, if any. Undoing an entry is `POST /outreach-events/{event_id}/void` (#81).

**Timeline.** `crm.follow_ups.timeline` adds the kind `follow_up` to the timeline of the contact, the deal an entry names and the contact's company: logged outreach and replies, auto-replies and bounces, voided entries, and the follow-up lifecycle (scheduled, final review, closed). Entries are read from the two tables at request time and rendered from `payload.event` and its parameters by `frontend/src/features/follow-ups/register.tsx`. A manual entry says "loggade", never "skickade" ([R1](../hard-rules.md#r1-never-send-email)). Email found in a mailbox is rendered by MAIL.

**Due-date job.** `compute_follow_up_due` ([background jobs](../background-jobs.md)) applies events nobody applied and recomputes flagged follow-ups (`crm.follow_ups.recompute`).

**Recompute after a settings change.** After Arbetsdagar or Uppföljning is saved, the page asks `GET /follow-ups/recompute/preview`; above 0 it shows "Räkna om öppna uppföljningar?". "Ja, räkna om" is `POST /follow-ups/recompute`: the open automatic follow-ups that would move get `needs_recompute` and one `recompute_batch_id`, and the job is enqueued; `GET /follow-ups/recompute/status?batch_id=` says when it is done and how many moved. A follow-up moved by hand (`manually_rescheduled`) never moves; nor does an attempt started by Hoppa över or Fortsätt, which is dated from the day the member acted and so is created with `manually_rescheduled` (#397). `original_due_date` keeps the first date. Each moved row's history carries the batch id; the job writes one `follow_up.recomputed` audit entry per batch. "Nej, gäller bara nya" calls nothing. All three endpoints need `org.settings.update`.

## Actions and undo (#91)

What a member does with one follow-up lives in `crm.follow_ups.actions` (no HTTP, runs in the caller's transaction, so the queue page's bulk endpoint (#90) can call it per row in a savepoint). The endpoints are in `crm.api.follow_up_actions`, under `/api/o/{org_slug}`, with `records.write`:

| Endpoint | Body | Effect |
|:--|:--|:--|
| `GET /follow-ups?contact_id=&deal_id=` | | The open follow-ups of a contact or a deal (the **Uppföljning** tab). |
| `POST /follow-ups` | `{contact_id?, deal_id?, due_date, owner_user_id?, note?}` | A manual reminder. |
| `PATCH /follow-ups/{id}` | `{note, expected_updated_at}` | The member's note (max 2,000 characters). |
| `POST /follow-ups/{id}/snooze` | `{preset}` (`tomorrow`, `two_working_days`, `next_week`) or `{date, confirm_non_working?}` | New `due_date`, `manually_rescheduled = true`, `snooze_count + 1`; `original_due_date` stays. A past date or one more than 365 days ahead is `422`; a day off without `confirm_non_working` is `409 non_working_day`. |
| `POST /follow-ups/{id}/skip` | `{mode, reason?}` (`next_attempt`, `end_sequence`) | `skipped`; `next_attempt` schedules the next attempt from today, or the final review when the maximum is reached. |
| `POST /follow-ups/{id}/complete` | `{channel?, schedule_next}` | Automatic rows with `schedule_next`: a manual sent event (`fulfilled_follow_up_id`) that counts as an attempt. Otherwise `done` / `manual_done`. |
| `POST /follow-ups/{id}/mark-replied` | | `record_reply` with `source = 'manual_entry'`; the sequence closes. |
| `POST /follow-ups/{id}/reassign` | `{owner_user_id}` | Active members who can edit records only; emits `follow_up.reassigned`. |
| `POST /follow-ups/{id}/close-sequence`, `/continue-sequence` | | A final review: "Avsluta – inget svar" or "Fortsätt följa upp". |
| `POST /follow-ups/{id}/cancel` | | Manual reminders only (`cancelled_by_user`). |
| `POST /follow-ups/undo/{token}` | | Applies the compensating change. |

Every mutation of an existing row carries `expected_updated_at`; a row somebody else changed meanwhile is `409 stale_write`, and an action that no longer fits the row's state is `409 follow_up_state`. The UI shows "Någon annan har redan hanterat den här uppföljningen" for both and refreshes. A follow-up of another organization is `404`.

**Undo.** Each action returns `undo_token` and `undo_seconds`. The compensating change is kept server side in Redis (`crm:undo:{token}`, `crm.follow_ups.undo`), bound to the organization and the member, single use, for 10 seconds (the key lives 15). The client never sends the previous state. Undoing puts back only the columns in `actions.RESTORABLE` and cancels any attempt the action created; history keeps both the change and the undo. An expired, used or foreign token is `404`. Without Redis an action still succeeds, without **Ångra**.

**Timeline.** Snoozed, reassigned and reopened follow-ups are added to the `follow_up` timeline entries, and a skip or an ended sequence shows its reason (`resolution_note`, migration 0050).

**Frontend.** `frontend/src/features/follow-ups/`: `FollowUpActionMenu` (keys `s` and `d`), the dialogs in `ActionDialogs`, `WorkingDayPicker` (days off greyed out with their reason; picking one asks first) and `useFollowUpMutations` (toast with **Ångra**). The **Uppföljning** tab on contact and deal pages lists the open follow-ups with their actions and **Ny påminnelse**.

## Queue and bulk (#90)

**Queue.** `GET /follow-ups/queue?owner=&kind=&q=&section=` (`crm.api.follow_up_queue`, `records.read`) is the **Följ upp idag** page. `owner` is `me` (default), `all` or a member's user id (somebody who is not a member matches nothing); `kind` is `all`, `automatic` (`no_reply` and `final_review`) or `manual`; `q` searches the contact's and the company's name, case-insensitive with the Swedish ICU collation and without accent folding ("ö" finds "Örebro Exempel AB", "ore" does not). "Today" is the organization's local date and working days come from its calendar. `crm.follow_ups.queue` builds the sections from a list (`SECTIONS`): `overdue` (before today, oldest first, the first 50; `section=overdue` returns all of them up to 1,000), `today`, `tasks` (#95, only with `tasks=true`, which the page sends while **Visa uppgifter** is on: open tasks due today or before of the same owner filter, unassigned ones included with `owner=all`, read through `crm.kunder.tasks.list_open_tasks` and `present`, so the section's `tasks` have the shape of the Uppgifter API; `q` matches the title and the linked records' names; `kind` does not apply), `upcoming` (the next 10 working days) and, only with `owner=all`, `ownerless` (the owner is no longer an active member who can edit records; such rows are in no date section). Rows sort by due date, then name with `collate "sv-SE-x-icu"`, then id. Open follow-ups only; a soft-deleted follow-up, contact or deal hides the row. One statement reads every section's rows with their counts, the contact, company, deal, owner, the latest sent outreach (`last_contact`) and whether a draft was opened; the response also carries `next_due_date` (for the empty state) and `max_attempts`. `GET /follow-ups/queue/contacts/{contact_id}/recent` is the side panel: the contact and its last three outreach events (a mail's subject is left out until #80's visibility rules exist).

**Bulk.** `POST /follow-ups/bulk` (`crm.api.follow_up_bulk`, `records.write`) takes `{action, items: [{id, expected_updated_at}], params}` with 1 to 200 unique ids and the actions `snooze`, `complete` and `reassign`; there is no bulk skip and no bulk draft (R9). `crm.follow_ups.bulk` runs the rows one after the other through the #91 functions, each in its own savepoint, in one transaction. A row that changed since the page loaded it, is not open, is not this organization's or does not fit the action (complete on a final review) is skipped with `stale_write`, `follow_up_state`, `not_found` or `invalid_action`, and nothing of it changes. What is wrong with the request itself rejects the batch before any row changes: a day off without `confirm_non_working` (`409 non_working_day`), a missing channel (`422 invalid_field`), or a new owner who is not an active member who can edit records (`422 invalid_field`, field `owner_user_id`, as for a single reassign). The answer is `{batch_id, applied, skipped, undo_token, undo_seconds}`: the batch id is the request id that every history row of the batch carries, the undo token (the merged plans of the applied rows, `POST /follow-ups/undo/{token}`) reverts exactly those rows, and one audit entry `follow_up.bulk_<action>` summarises the batch. A bulk reassign delivers its rows as one `BatchReassigned` event (`events.on_batch_reassigned`, one notification in #96) instead of one `Reassigned` per row.

## Templates and Öppna utkast (#92)

**Templates.** A follow-up template is a MAIL template (`email_templates`, #72) with `purpose = 'follow_up'` and an `attempt_number` from 1 to 10 for one attempt, or null for every attempt. Migration 0052 checks both rules in the database, after clearing the attempt number of older rows outside them (the API allowed 1 to 20 on any purpose before). `pick_follow_up_template` (`crm.follow_ups.templates`) takes the default for the attempt, then the default for every attempt, in the contact's language and then the organization's. With neither, the draft uses the built-in text of `builtin_template`, which is "Sista uppföljning" only from the organization's `max_attempts` on. Every organization starts with six defaults ("Uppföljning 1", "Uppföljning 2" and "Sista uppföljning", in Swedish and English), seeded at creation and, for organizations that already existed, by migration 0052. "Sista uppföljning" is seeded for attempt 3, the default maximum: an organization that raises its maximum should move it to its new last attempt in **E-postmallar** ("Används för uppföljning nr").

**Öppna utkast.** `POST /follow-ups/{id}/draft` (`crm.api.follow_up_drafts`, `records.write`, body `{open_anyway, template_id}`) is `crm.follow_ups.drafts.open_follow_up_draft`, whose module docstring walks through the steps. The CRM only prepares a draft that the member sends; the follow-up is closed by send detection (#89) or by **Ja, markera som skickat** on a fallback draft (`fulfilled_follow_up_id`), never by opening the draft. A reply in the thread is two Graph calls that need only `Mail.ReadWrite`: `createReply` with explicit `toRecipients` (never `comment`), then a `PATCH` that puts the CRM's text above the quoted thread and sets the correlation id. Calls for the same follow-up are serialized. A pending Outlook row younger than `IN_FLIGHT` (the slowest create the Graph client allows, about six minutes) makes a second call wait for its outcome instead of creating another draft.

**Known limitation.** If `createReply` succeeds but the `PATCH` after it fails outright (an error rather than a timeout), the reply stays in the member's Drafts without the CRM's text or the correlation id. The next click cannot find it and makes a new reply. The CRM never deletes anything in a mailbox, so the member deletes the empty one. A timed-out `PATCH` that did arrive is found again as usual.

**Queue.** Each queue row carries `draft: {available, reason}`, where `reason` is `no_contact`, `no_email` or `do_not_contact`. The button is disabled with the matching tooltip, and `o` opens the draft of the active row.

## Nästa uppföljning (#93)

`people.next_follow_up_date` and `deals.next_follow_up_date` (migration 0053) hold the earliest `due_date` of the record's **open**, not soft-deleted follow-ups, or null. A trigger on `follow_ups` (`crm_follow_ups_next_date`, after insert, delete and updates of `status`, `due_date`, `deleted_at`, `contact_id` and `deal_id`) recomputes the column of the contact and the deal of the old and the new row, so every path keeps it: the engine, the actions, the queue's bulk actions, Överlämning, merges and their undo, the Papperskorg and erasure. It runs as the caller under the organization's row-level security. The column is bookkeeping: it writes no history row and does not change the record's `updated_at` (the stale-write token), and it is not editable through `PATCH`.

Both entities register it as a sortable, filterable date field with `due=True`, so the date filters also offer **Försenad** (`overdue`: before today in the organization's time zone). On Affärer, **Saknas** (`empty`) matches open deals only (`FieldSpec.empty_condition`): a won or lost deal needs no next step. The record page's **Uppföljning** section (`NextFollowUpSection`) sets the date by creating a manual follow-up (`POST /follow-ups`, with Ansvarig defaulting to the record owner and "Vad ska följas upp?" as its note), changes a manual one (snooze, reassign, note), and asks whether to move an automatic one (snooze) or add a separate reminder; clearing cancels a manual reminder after "Ta bort påminnelsen?", and an automatic follow-up is handled in Följ upp idag. A member's manual follow-up shows on the timeline as `next_date_set`: "Adam satte nästa uppföljning till fre 15 jan". Kanban cards show "Följ upp 4 dec" (red when overdue) and "Ingen uppföljning" on open deals without one.
