# Synced email on records and who sees it

Synced Outlook mail shows up where a member works: on the record timeline and in the
**E-post** tab of a Kontaktperson, a Företag and an Affär (#80). Each member decides how much
of their own synced mail the rest of the organization sees.

Code: `src/crm/mail/redaction.py` (the rule, pure), `src/crm/mail/repo/email_viewer.py`
(the only read path that returns stored mail to a member), `src/crm/mail/timeline.py`
(timeline kind `email`), `src/crm/api/record_emails.py`, `PUT /mail/visibility` in
`src/crm/api/mail_connect.py`. Frontend: `frontend/src/features/mail/timeline/` and
`frontend/src/features/mail/settings/VisibilitySection.tsx`.

## Share levels

**Inställningar → E-post → Vem i {organisation} ser dina e-postmeddelanden?** sets
`mail_account_org_links.share_level` for the member's link to that organization:

| Level | Label | The other members see |
|:--|:--|:--|
| `metadata` | Bara avsändare, mottagare och datum | sender, recipients and date; subject and body hidden |
| `subject` | Även ämnesraden (default) | also the subject; the body hidden |
| `full` | Hela meddelandet | the whole message |

- The member always sees everything in their own messages.
- A message found in several members' mailboxes uses the **most permissive** level among
  them: if one recipient shares it fully, its content is already shared.
- The level is applied when the mail is read, never copied into the message, so a change
  applies at once to mail that is already synced.
- **Öppna i Outlook** (`webLink`) is given only to a member in whose mailbox the message
  was found: it opens their own mailbox.
- A change is recorded in history (`mail_account_link`, field `share_level`).
- **Standard för nya anslutningar** (admins, `settings.mail.default_email_share_level`) is
  the level a new link starts at. Changing it does not touch existing links.

The placeholders are **Ämnet är dolt** for a hidden subject and **Innehållet delas inte av
{namn}** for a hidden body, with the name of a member whose mailbox it came from.

## Where mail shows

| Record | Mail with a participant who is … | Drafts |
|:--|:--|:--|
| Kontaktperson | the contact | the contact's |
| Företag | linked to the company, or one of its people (removed people included) | the company's and its people's |
| Affär | the primary contact, the company or one of its people | those prepared from the deal |

Prepared drafts (#74) are CRM records a member wrote in the CRM, so they are shown in full
with their status: **Ej skickat ännu**, **Skickat**, **Ej skickat**, **Utkastet raderades**.

Timeline sentences: **Utkast skapat**, **E-post skickad**, **E-post mottagen**, **Svar
mottaget** (highlighted), **Autosvar**, **E-post studsade**. Auto-replies and bounces that
belong to a stored message show once, as the email item; the follow-up engine's own entries
cover only those without a message.

**Följ upp idag** (#384) adds the last email's subject to a row: "Senast kontaktad: … ·
E-post · ”{ämne}”". The side panel (**Snabbvy**) does the same for its last three
contacts. A synced mail's subject comes from `email_viewer.subjects_for_viewer`, so it
follows the levels above. A hidden subject leaves the line without the subject and shows
no placeholder. When a member logs an email by hand, its subject is the text they typed,
and it is always shown. The copy of the subject that send detection keeps on the outreach
event is never shown as it is.

The **E-post** tab filters on Alla / Skickade / Mottagna / Utkast, loads 50 at a time and
collapses three or more consecutive messages of one conversation into **Tråd: {ämne}
({n} meddelanden)**. With nothing to show it offers **Skriv e-post**, or **Anslut Outlook**
when the member has no mailbox linked here.

## API

| Method and path | What |
|:--|:--|
| `GET /o/{org}/records/{person\|company\|deal}/{id}/emails?filter=&cursor=` | the record's mail and drafts, newest first, 50 per page, already redacted for the caller |
| `GET /o/{org}/emails/{message_id}` | one message with `body_text`, for **Visa hela meddelandet** |
| `PUT /o/{org}/mail/visibility` `{share_level}` | the caller's own level in this organization |
| `GET /o/{org}/timeline/{type}/{id}` | includes kind `email`, redacted for the caller |

A message in another organization, or not linked to the record, is a 404. Bodies are
returned and shown as plain text, never as HTML.

## Keeping it the only read path

`tests/unit/test_email_tables_access.py` fails when a module outside `src/crm/mail/repo/`
names `email_messages`, `email_participants` or `email_message_sources` without an entry
in its `ALLOWED` list, each with a reason (system jobs that return nothing to a member, the
GDPR register extract, the seed). Anything new that shows mail to a member goes through
`email_viewer`.
