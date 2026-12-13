# Möten: read-only calendar sync (#127)

A member can let the CRM read their Outlook calendar so meetings with customers show on
contacts, companies and deals. It is read-only: the CRM never creates, changes, accepts or
deletes anything in a calendar, and never sends an invitation (R1).

## Consent: "Anslut kalender"

Inställningar → E-post → **Kalender** → **Anslut kalender** runs the Outlook connect flow
again (`GET /api/o/{org}/mail/microsoft/connect?calendar=1`) with one more scope,
`Calendars.ReadBasic` (incremental consent; `MICROSOFT_CALENDAR_SCOPES` in
`src/crm/mail/scopes.py`). The same tokens serve mail and calendar; nothing new is stored.
When Microsoft grants it (a tenant admin's `Calendars.Read` counts too), the calendar is on
for that organization only (`mail_account_org_links.calendar_enabled`, audit
`calendar.connected`), and the page returns with `?calendar=connected`. Without the grant
it returns with `?calendar_error=scope_missing` and nothing changes. A tenant that needs an
administrator's approval shows "Din organisations Microsoft-administratör behöver godkänna
kalenderåtkomst" (status `needs_consent`).

`Calendars.ReadBasic` excludes bodies, attachments and extensions, so the CRM cannot read
them even by mistake. `Calendars.ReadWrite` and `Calendars.ReadWrite.Shared` are in the
forbidden-scope list with the send scopes ([never-send.md](never-send.md)).

## What is read and kept

The worker reads `/me/calendarView/delta` (`src/crm/meetings/graph.py`) for a window of 30
days back and 90 days ahead, re-centred weekly, with `Prefer: IdType="ImmutableId",
odata.maxpagesize=50, outlook.timezone="UTC"`. Each organization where the calendar is on
gets its own copy (`calendar_events`, `calendar_event_participants`) of the meetings it may
keep:

| Meeting | Stored? |
|:--|:--|
| Private or confidential (Outlook "Privat") | Never; a stored copy is removed |
| Only members, or only people at the mailbox owner's own company domain | Never (internal) |
| A participant on the member's or the organization's exclusion list (#83) | Never |
| Anything else | Time, all-day, cancelled, online, organizer, participants (address, name, response) and, unless "Visa bara tid och deltagare", the subject |

Participants are matched to contacts and members by address (`load_directory`, like mail);
a contact who gets or loses an address is rematched (`rematch_meetings`). A meeting removed
or made private in Outlook is soft-deleted at the next run.

**Dela med organisationen** (`PUT /calendar/share`): `subject` (default) or `time_only`.
Switching to `time_only` clears the stored subjects of the member's meetings in that
organization at once; switching back reads the window again.

## On records

`GET /api/o/{org}/records/{person|company|deal}/{id}/meetings` ("Kommande möten", the next
five, one per series) and the timeline kind `meeting` with the chip **Möten**
(`src/crm/meetings/records.py`). A contact shows its own meetings, a company those of its
contacts, a deal those of its contact person and its company's contacts (a closed deal
only those up to its close). One meeting synced by several members is one item (by
iCalUId) listing every member who has it. Another organization's record is 404.

## The job

`calendar_sync_tick` (cron at :04, :19, :34, :49; heartbeat `calendar_sync`, 45 min) asks
`crm_calendar_due_mailboxes()` for mailboxes with the calendar on somewhere, not locked,
not throttled and not read in the last 10 minutes, and enqueues `calendar_sync_mailbox`
(job id `calendar-sync:<mailbox>`, at most two at a time). One run
(`src/crm/meetings/sync.py`) holds a 10-minute lease, follows `@odata.nextLink` pages for
up to 240 seconds (`partial` keeps the next link) and stores the `@odata.deltaLink`;
both links are encrypted (`calendar_sync_states`, user-level like `mail_sync_cursors`).

| Graph answers | The run |
|:--|:--|
| 401 | refreshes the token once; a second 401 marks the mailbox `needs_reauth` |
| 410, `SyncStateNotFound`, a cursor that is not a Graph URL | reads the window again, once per run |
| 429, 503 | stops; `retry_after` from `Retry-After` (default 5 min) |
| 403 | status `needs_consent` |
| anything else | counted; `failing` after 5 in a row, and the next tick tries again |

## Disconnecting

**Koppla från kalender** (`POST /calendar/disconnect`) turns the calendar off for that
organization. "Behåll mötena på kundkorten" (default) keeps the stored meetings; "Ta bort
mina synkade möten" soft-deletes them. Audit `calendar.disconnected` with the choice and
the count. Removing a member's mailbox link (#70) stops the calendar there too.

## GDPR

A register extract includes the contact's meetings as `moten.json`. A permanent erasure
deletes the contact's participant rows, and whole meetings with no other external
participant (the subject may name them). A merge moves the participant rows to the
surviving contact.
