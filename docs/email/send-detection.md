# Send detection

The CRM creates drafts and never sends them (R1, [never-send.md](never-send.md)), so it
has to notice afterwards that a person pressed Send. Only then is the contact
**Kontaktad**, and only then does the follow-up timer start (#87). This is #81; reply
detection is #82.

Code: `src/crm/mail/send_detection.py`, `src/crm/mail/outreach_events.py`,
`src/crm/mail/outreach_hooks.py`, `src/crm/mail/draft_lifecycle.py`,
`src/crm/worker/jobs/mail_draft_lifecycle.py`, `src/crm/api/outreach_events.py` and the
mark-sent endpoint in `src/crm/api/email_drafts.py`. The `outreach_events` table belongs
to migration `0047_outreach_events_and_follow_ups.sql` (#87).

## Four paths

Microsoft documents immutable ids only for sends made through Graph, not from Outlook on
the web, the desktop or the phone, so detection is layered. Every path looks only at
drafts with status `created`.

| Path | `match_method` | When it runs | How |
|:--|:--|:--|:--|
| 1 | `immutable_id` | After each mailbox sync (`check_created_drafts`) | The provider says the draft's message is no longer a draft. A 404 is only noted (`status_reason = 'not_found'`) |
| 2 | `immutable_id`, `internet_message_id`, `correlation_header` | The post-ingest hook, for every stored outbound message | The message's provider id, `internetMessageId` or `X-Algamo-CRM-Draft-Id` header is the draft's |
| 3 | `heuristic` | Same hook | The same member, the draft's recipient, the same subject (without `SV:`, `RE:`, `VB:`, `FW:`, `Fwd:`, case and whitespace), within 7 days after the draft was prepared. Also finds .eml, mailto and copied drafts |
| 3b | `heuristic_recipient` | Same hook | The subject was changed in the mail program: the same member and the draft's recipient within 2 days, only when exactly one prepared draft to that recipient is waiting |
| 4 | `manual` | The member says so | **Har du skickat mejlet?** after a fallback in the compose dialog, or **Markera som skickat** on the chip **Utkast – ej skickat ännu** on the contact page. Works without a mailbox |

`match_method` is logged per detected draft (no personal data), to learn which path works
for which mail client.

## What a detected send does

In one transaction (`mark_draft_sent`):

- the draft becomes `sent` with `sent_at`, `sent_message_id` and `match_method`;
- one `sent` event per To contact (`recipient_role = 'to'`) and one per Cc contact
  (`'cc'`) in `outreach_events`. The table's unique indexes keep several paths from
  recording the same send twice;
- the To contact's **Senast kontaktad** moves forward, and their status moves from
  `not_contacted` to `contacted`. The rule uses the system option values, not the labels
  an organization may have renamed, and never moves a contact down from "Har svarat" or a
  later status. A Cc is only recorded;
- field history shows the sending member with source *via e-postsynk* (*IMAP-synk* or
  *Gmail-synk* for those mailboxes; or the member who marked it by hand);
- the follow-up engine applies the event in the same transaction
  (`apply_outreach_event`). A draft prepared for a follow-up (`email_drafts.follow_up_id`,
  #92) records it as the event's `fulfilled_follow_up_id`, and the engine closes that
  follow-up as `done` / `sent` (#89).

After the commit, subscribers registered with `on_outreach_event` are called
(`crm.mail.outreach_hooks`); never for a transaction that rolled back.

## Mail sent directly from Outlook

An outbound message to a known contact that matches no draft also gets a `sent` event
(`source = 'graph'`, `imap` or `gmail` by mailbox, no draft), under the same status rule. The organization setting
**Räkna även e-post som skickats direkt från Outlook (utan CRM-utkast)**
(`mail.count_direct_outlook_sends`, default on) turns this off; admins change it under
Inställningar → E-post → Synkning.

## API

```
POST /api/o/{org_slug}/mail/drafts/{draft_id}/mark-sent     {sent_at?}
POST /api/o/{org_slug}/outreach-events/{event_id}/void      {reason?}
```

- Mark-sent needs `records.write`; `sent_at` defaults to now and may not be in the future
  or before the draft was prepared. Marking a sent draft again changes nothing. Audit
  `email_draft.marked_sent`.
- **Ångra** (void) is only for outreach a member entered or marked by hand: an event
  found by mailbox sync answers 409 `not_voidable`. The event stays, marked as voided,
  and a follow-up it started that is still open is cancelled. The contact's status is not
  changed back. History and audit (`outreach_event.voided`) record it.
- Both answer 404 for another organization's ids.

## Lifecycle of unsent drafts

The daily job `mail_draft_lifecycle` (04:10) changes statuses only; nothing is deleted:

| Becomes | When |
|:--|:--|
| `deleted` (**Utkastet raderades**) | The provider answered 404, and 14 days after the draft was prepared no sent message has matched |
| `abandoned` (**Ej skickat**) | Still unsent 30 days after it was prepared |
| `unknown` | The draft's mailbox is no longer linked to the organization or no longer connected. Marking by hand still works |

## Isolation

A message is stored per organization (#77), and the hook runs in that organization's
transaction: it is only ever compared with that organization's drafts and contacts, even
when the same mailbox feeds several organizations and the same person is a contact in
each.
