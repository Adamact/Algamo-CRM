# Reply detection

The follow-up queue should chase only people who have **not** answered. Every stored
inbound email is therefore classified and recorded as an outreach event for the contact
it concerns (#82). Send detection is [send-detection.md](send-detection.md) (#81); the
follow-ups themselves are the engine's (#87).

Code: `src/crm/mail/classify.py` (pure), `src/crm/mail/reply_detection.py` (the
post-ingest hook), `record_inbound` and `mark_replied` in
`src/crm/mail/outreach_events.py`, `src/crm/api/contact_outreach.py`.

## Classification

`classify(message)` reads only the headers the sync kept, Outlook's message class, the sender
and the subject. The message class (`PidTagMessageClass`, extended property `String 0x001A`,
read with `$expand` together with the headers, #89) is checked first, because
`internetMessageHeaders` can be missing: `REPORT.IPM.Note.NDR…` is a bounce and
`IPM.Note.Rules.OofTemplate.Microsoft` an auto-reply.

| Kind | When |
|:--|:--|
| `bounce` | The sender is `mailer-daemon@`, `postmaster@` or an Exchange `MicrosoftExchange…@` system address; or `Content-Type` is `multipart/report`; or the subject contains **Undeliverable**, **Det gick inte att leverera**, **Olevererbart**, **Delivery Status Notification** or **Mail delivery failed** |
| `auto_reply` | `Auto-Submitted` is present and not `no`; or `X-Autoreply` / `X-Autorespond` is present; or `Precedence` is `auto_reply`, `bulk` or `junk`; or the subject (after `SV:`, `RE:` …) starts with **Automatiskt svar**, **Autosvar**, **Frånvaro**, **Frånvarande**, **Automatic reply**, **Out of Office** or **Abwesenheitsnotiz** |
| `normal` | Everything else |

A bounce wins over an auto-reply (delivery reports are auto-submitted too).
`X-Auto-Response-Suppress` alone means nothing: Exchange sets it on ordinary mail.

## What is recorded

For an inbound message whose sender is not a member of the organization:

| Event | When | Effect |
|:--|:--|:--|
| `reply` | The sender is contact C and the message arrived after an outreach to C; **or** somebody else (a colleague, an unknown address) answered in the same conversation as an outreach to C. It counts whichever member's mailbox received it | `last_reply_at`; the status becomes **Har svarat** (see below); the engine closes the open follow-up |
| `auto_reply` | An automatic reply, for the sender's contact or the conversation's contact | The message is flagged `is_auto_reply`; the follow-up stays open (the engine notes the signal) |
| `bounce` | A delivery report, for the contact(s) the conversation's outreach went to | The message is flagged `is_bounce`; the contact page shows **E-postadressen studsade** until the contact writes again |
| `received` | A contact wrote without any earlier outreach (or, with the setting below off, outside the outreach's conversation) | Recorded only |

The organization setting **Räkna alla senare mejl från kontakten som svar, även utanför
tråden** (`mail.count_any_message_as_reply`, default on; #126) decides whether a message
from contact C in another conversation counts. Off, only C's answer in the outreach's own
conversation (In-Reply-To/References, the same thread) is a `reply`. Admins change it under
Inställningar → E-post → Synkning. It applies to every mailbox, Outlook, IMAP and Gmail
(#125, [gmail.md](gmail.md)) alike.

Events are deduplicated per message, contact and type, so re-ingesting a page, or the
same message arriving in two members' mailboxes, records nothing new. After the commit,
`on_outreach_event` subscribers are called (#81).

## The status rule

A reply moves the contact to `replied` (**Har svarat**) only from `not_contacted` or
`contacted`. Any other status is further along (meeting booked, customer, not
interested …) and is left alone; the event is still recorded. The rule uses the system
option values, not the labels an organization may have renamed.

The status moves only for the **first** reply after the latest outreach. So a backfill
with five old replies makes one status change, and when a member sets the status back by
hand, more mail in the same exchange does not overwrite it: only a reply to a newer
outreach does. History shows the mailbox sync as the actor (**E-postsynk**).

## By hand

A reply the CRM did not see (no synced mailbox, a phone call) is logged through the
outreach log (#88), which records the same `reply` event and applies the same status
rule (`mark_replied`).

```
GET /api/o/{org_slug}/people/{contact_id}/outreach
```

returns `last_contacted_at`, `last_reply_at`, `last_bounce_at`, `last_auto_reply_at` and
`bounced` for the contact page; 404 for another organization's contact.

## Isolation

The hook runs in the transaction of the organization that stored the message, and only
looks at that organization's contacts and outreach. When one mailbox feeds two
organizations that both know the sender, a reply to organization A's outreach is a
`reply` in A and plain `received` mail in B.
