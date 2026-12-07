# Notifications (#96)

In-app only. The CRM never sends email (R1), and it sends no notification email, SMS or push either. `tests/unit/notifications/test_no_mail_import.py` checks two things: the notification code never imports `crm.mail`, and importing it loads no mail provider.

## Data

`notifications` and `notification_preferences` (migration 0054) follow the org-table template: RLS, soft delete and field history.

- **A notification** stores its `type`, `params` (counts only), `link_path`, an optional record (`entity_type`, `entity_id`), an optional actor, a `dedupe_key` and `read_at`.
- **Names are read when shown.** The record's name and whether it is deleted (`entity_deleted`), and the actor's name, are read at display time. A rename shows, a deleted record is reported as deleted ("Posten är borttagen"), and a GDPR erasure leaves no name behind in the table.
- **Text is rendered by the app** from `type` and `params` through i18n, so the same row works in every UI language.
- **`link_path`** is a path inside the organization (`/follow-ups`, `/people/<id>`, `/uppgifter`). The app puts it under `/o/<slug>`. `check_link_path` and a database check refuse anything else: `//host`, `https://…`, backslashes and whitespace.
- **`dedupe_key`** is unique per recipient (`summary:2026-12-03`, `reply:<event id>`). Creating a notification twice is a no-op.
- **Preferences** are one row per member and type, created only when a type is turned off. No row means on. A change writes field history (old → new) and the audit middleware logs the request.

## Producers

`crm.notifications.service.notify` creates nothing when:
- the recipient is the actor;
- the recipient is not an active member;
- the recipient has turned the type off;
- the dedupe key already exists for them.

**Event-driven producers** (`crm.notifications.producers`) run in the same transaction as the change:

| Type | Event | Notes |
| --- | --- | --- |
| `task_assigned` | `task.assigned` (#94) | Links to Uppgifter. |
| `follow_ups_reassigned` | `follow_up.reassigned` (#91), one bulk batch (#90), handover completed (#31) | One notification per batch, `{count}`. A handover also has `{records}`. |
| `reply_received` | `follow_up.reply_received` (#87) | The follow-up's owner, once per reply (`reply:<outreach event id>`), linking to the contact. |

**Date-based producers** run in the worker job `generate_daily_notifications`, every 15 minutes (`crm.notifications.daily`). Per organization, from 07:00 local time on a working day of its calendar (#86), each active member gets:

| Type | What | Notes |
| --- | --- | --- |
| `task_due` | One per task due today. | |
| `final_review_due` | The final-review follow-ups due today or earlier, `{count}`. | |
| `daily_summary` | `{due, overdue, tasks}`: "Dagens uppföljning: 5 att följa upp (2 försenade) · 3 uppgifter att göra" (tasks due today or earlier, as the Uppgifter badge). | Not made when every count is zero. |

On weekends, holidays and aftons the organization does not work, nothing is made. The first run after 07:00 adds a `notification_daily_runs` row for the organization and local date, in the same transaction as the notifications, and later runs that day skip the organization. The notifications are a morning digest: a task created at 14:00 and due today gets no `task_due` that afternoon. An overlapping run waits on the row's key and then skips. If the worker was down at 07:00, the first run after it comes back does the day's work. Dedupe keys carry the local date as a second guard.

## API and counts

`/api/o/{slug}/notifications…` (`crm.api.notifications`) always returns the caller's own notifications in the organization of the URL:
- the list, newest first, 20 per page with a cursor;
- the summary;
- mark one read, mark all read;
- the preferences (GET and PUT).

`summary` returns the unread count and the sidebar badges:
- **Uppföljning:** the caller's Försenade + Idag. This is `crm.follow_ups.queue.due_counts`, which counts over the queue's own `base` statement.
- **Uppgifter:** the caller's open tasks due today or earlier.

The app polls the summary every 60 s, only while the tab is visible.
