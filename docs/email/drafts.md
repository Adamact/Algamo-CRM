# Prepared emails (drafts)

The CRM prepares an email for a contact and a person sends it from their own mail client
(R1, [never-send.md](never-send.md)). This is the server side (#74); the compose dialog
is #75 and send detection is #81.

Code: `src/crm/mail/drafts.py` (service), `src/crm/api/email_drafts.py`,
`src/crm/mail/mime.py`, `src/crm/mail/mailto.py`, the draft methods of
`src/crm/mail/graph/provider.py`; migrations `0044_email_drafts.sql` and `0046_membership_mail_preferences.sql`.

## Five ways to open a draft

| `open_method` | What happens | Needs a mailbox |
|:--|:--|:--|
| `outlook_web` | A draft is created in the member's own Outlook (Graph `POST /me/messages`, Mail.ReadWrite) and opened through its `webLink` | Yes: the member's own mailbox with an active link in the organization |
| `gmail` | **Öppna i Gmail** (#124): a prefilled Gmail compose window in a new tab (`crm.mail.google.compose`), plain text, no attachments, no Google scope and no API draft. Over 1 800 characters the window opens with recipients (To and Cc) and subject only and the text is copied ("Texten är kopierad – klistra in den i mejlet"); if even those do not fit, the link leaves out Cc, then the subject, then the last To recipients, and the dialog lists what to add by hand. A quote's PDF is attached by hand (the button says so). The CRM cannot see the send, so the member is asked **Har du skickat mejlet?** ([ADR 0004](../adr/0004-gmail-scopes.md)) | No |
| `eml` | A downloadable `.eml` file with `X-Unsent: 1`, which desktop Outlook opens as an editable draft | No |
| `mailto` | A `mailto:` link (RFC 6068); not built when it would be longer than 1 800 characters | No |
| `clipboard` | Subject line, text and recipients to copy | No |

Every way writes a row in `email_drafts`, so the timeline and send detection work the
same whichever way was used. The fallbacks make no Graph call.

## Attachments

A quote with a PDF (#122, `crm.attachments`) gets **Förbered e-post med offert**: the
current version is attached to the Outlook draft (`email_drafts.attachment_id`, and the
quote's Historik says "… (PDF version 2)"). Still Mail.ReadWrite only, nothing sends (R1):

- under 3 MB: `POST /me/messages/{id}/attachments` with a `fileAttachment` (base64);
- 3–10 MB: `POST /me/messages/{id}/attachments/createUploadSession`, then the bytes `PUT`
  in sequential chunks of 3.2 MB (a multiple of 320 KiB) to the returned `uploadUrl`. That
  URL must be `https` on a Microsoft host (`*.office.com`, `*.office365.com`,
  `*.outlook.com`, `*.microsoft.com`); it carries its own token, so the mailbox's token is
  not sent with it and the URL is never logged.

If attaching fails, the half-made draft is deleted (`DELETE /me/messages/{id}`), the row is
`failed` (`attachment_failed`) and the member sees "Bilagan kunde inte bifogas – försök
igen". If even the deletion fails the row is `unknown` (and not in the quote's Historik);
the member's next **Förbered e-post med offert** for that quote first looks that draft up
and deletes it (`discard_half_made`; best effort, tried again each time while the mailbox
cannot be reached), so no draft without its PDF stays in Utkast. The `.eml`, `mailto:` and copy fallbacks cannot carry a file: the answer's
`attachment.attached` is false and the UI says "Bilagan kan inte bifogas automatiskt –
ladda ner PDF:en och bifoga den själv" with **Ladda ner PDF**. A provider declares
`supports_attachments`.

The quote's PDF itself (upload, versions, "Ta bort", "Återställ", download) is
`src/crm/attachments/service.py` and `src/crm/api/attachments.py`: only `%PDF-` files up
to 10 MB; an identical file adds no version ("Filen är redan uppladdad"); versions are
allocated with the quote row locked; each file is encrypted with its own key, which is
stored Fernet-encrypted in `attachments.key_enc`, and written atomically to
`CRM_FILES_DIR` (`src/crm/storage/files.py`). Backups and restores: [operations.md](../operations.md#backup-och-återställning).

GDPR: a quote's PDFs count as its contact person's data (`attachments` in
`src/crm/gdpr/registry.py`). A register extract (#115) lists every version by file name,
size and date under the quote in `relationer.json`; the file itself is not in the extract.
A permanent erasure of the contact deletes every version ([gdpr.md](../security/gdpr.md)).

## Utskick: many drafts at once (#144)

An outreach batch prepares one personal Outlook draft per contact. Still Mail.ReadWrite
only, and still one recipient per draft: no Cc or Bcc of other contacts, nothing sends
(R1). The member opens each draft in the Outlook folder **CRM-utskick** and sends it.
Code: `src/crm/outreach/` (`batch.py` the preview and actions, `runner.py` the job),
`src/crm/api/outreach_batches.py`, migration `0077_outreach_batches.sql`. The wizard (#145):
`frontend/src/pages/outreach/` and `frontend/src/features/batch-outreach/`, at
`/o/{org}/utskick` (list), `/utskick/ny` (Mottagare, Mall, Förhandsgranska, Bekräfta),
`/utskick/{id}` (report, polled every 2 s while running) and `/utskick/guide`. It starts
from **Skapa utkast för flera** in the bulk bar of Kontakter and Företag and from
**Skapa utkast för vyn** in the view menu, both unavailable without a linked Outlook.

1. **Preview** (`POST /api/o/{org_slug}/outreach-batches`): the recipients are a selection
   of contacts or companies (`ids`, or `filter_snapshot: {search, filters}` for "Markera
   alla som matchar"; a company stands for its primary contact: the first-added live
   contact with an address) or a saved view (`saved_view_id`), resolved once.
   `POST .../outreach-batches/recipients` takes the same selection and answers who is
   included and who is skipped and why, storing nothing (the wizard's first step). Each recipient's email is
   rendered with the template renderer (#72) and stored. Skip rules, in order:
   `duplicate_in_batch` (the same contact twice), then `batch_draft_skip_reason` from #138
   (`deleted`, `do_not_contact`, `not_interested`, `no_email`, `suppressed`), then
   `open_draft_exists` (an unsent CRM draft to the contact). A variable without a value and
   without a fallback makes the item `missing_variable`: the batch cannot start until the
   member writes that text ("Redigera för den här personen") or excludes the contact.
   More than `batch_max_size` recipients (default 50, at most 200) is 422
   `batch_too_large` ("Max {n} mottagare per utskick – minska urvalet.").
2. **Start** (`.../start`): only the member who made the batch (the drafts go to their
   mailbox), with a linked Outlook mailbox. The skip rules run again; the per-member daily
   cap (`batch_daily_draft_cap`, default 200, the organization's local day, across
   batches) is 409 `batch_daily_cap` ("Du har nått dagens gräns för utkast ({n}). Försök
   igen i morgon."). The batch is `queued` and the `outreach_batch` job is enqueued.
3. **The job** makes the drafts one at a time, at least `OUTREACH_PACE_SECONDS` (1 s)
   apart, never two batches in one mailbox at once. Before each draft the skip rules run a
   third time (a contact suppressed since the start is skipped). Each draft goes through
   this service with the item's pre-generated draft id, so a crash between Graph creating
   the draft and the CRM storing it never gives two drafts: the retry finds it by its
   correlation id in the folder. The folder is found by name or created
   (`GET`/`POST /me/mailFolders`) and remembered per mailbox; if the member deleted it, it
   is made again. Graph 429/503: `Retry-After` honoured, then exponential backoff with
   jitter, at most 5 attempts per item, then `failed`. A mailbox that needs signing in
   again ends the batch: every remaining item `failed` with `needs_reauth` ("Anslut Outlook
   igen"); **Försök igen** (`.../retry-failed`) after reconnecting makes only the missing
   drafts. **Avbryt** (`.../cancel`) leaves the remaining items out (`cancelled`); drafts
   already in Outlook stay there.
4. **Afterwards** nothing is new: the drafts are `email_drafts` rows with `batch_id`, so
   send detection (#81) marks them sent and logs the outreach, reply detection (#82) and
   the follow-up engine work as for one draft, and unsent drafts become `abandoned` by
   the usual rules. The contact's timeline shows the draft with its batch (`batch: {id,
   name}`). The report (`GET .../{id}`) shows each item's draft status, whether the
   contact replied and the next open follow-up.

Settings: the section `outreach` (`PATCH /settings/sections/outreach`, admins); no settings
page yet. Audit: `outreach_batch.created`, `.item_updated`, `.started`, `.cancelled`,
`.retried`, `.completed`, `.deleted` (counts and flags, never names, addresses or text),
plus `email_draft.created` per draft with `batch_id`. A GDPR erasure deletes the person's
batch items; a register extract includes them as `utskick.json`. Merging contacts leaves a batch's items on the contact they were made for;
the draft follows the survivor.

## API

```
POST /api/o/{org_slug}/mail/drafts
     {draft_id, contact_id, to, cc?, subject, body_text, template_id?, deal_id?, open_method}
GET  /api/o/{org_slug}/mail/drafts?contact_id=…&since=…
GET  /api/o/{org_slug}/mail/drafts/{draft_id}/eml
```

- `draft_id` is a UUID generated by the client. It is the row's id, the idempotency key
  and the correlation id written into the Outlook draft.
- Creating needs `records.write` and counts against the `draft_create` rate limit
  ([rate-limits.md](../security/rate-limits.md)).
- `to` must be addresses of the contact; `cc` must be addresses of contacts in the same
  organization. The contact, deal and template must be live records of the organization.
  Anything else answers 404, as if it did not exist.
- The text is plain text. The server escapes it and converts it to HTML with the same
  helper as the templates (`text_to_html`, [templates.md](templates.md)).
- The answer for `outlook_web` is `{draft_id, status, open_method, url}`; for the
  fallbacks `{draft_id, status, open_method, eml_url, mailto_url, mailto_reason,
  clipboard}` (`mailto_url` is null with `mailto_reason: "too_long"` over the limit).
  `gmail` adds `gmail_url` and `gmail_body_in_url` (false: the link carries no text and
  the UI copies it).
- The list returns the 50 newest drafts (of one contact with `contact_id`) without their text. Drafts are CRM
  records: every member of the organization sees them, whatever their mailbox visibility
  (#80). The link into Outlook is only returned to the member whose mailbox holds the draft.
- The `.eml` download is only for the member who prepared the draft.

Refusals:

| Status and code | When |
|:--|:--|
| 404 `not_found` | A contact, deal, template or Cc address that is not in this organization |
| 409 `do_not_contact` | The contact or a Cc is marked "Kontakta inte" (#111), or an address is on the GDPR suppression list (#116). The UI shows **Kontakten har bett att inte bli kontaktad** |
| 409 `mailbox_not_linked` | `outlook_web` without a mailbox linked in this organization |
| 409 `reauth` | The mailbox needs **Anslut igen**, or Graph refused the token twice |
| 409 `draft_id_conflict` | The id is already used by another member or organization |
| 422 `invalid_field` | A recipient that is not the contact's address (`not_contact_email`), an empty subject or text |
| 502 `draft_failed` | Graph refused (`reason`: `forbidden`, `mailbox_not_found`, `throttled`, `provider_unavailable`, `provider_error`) |
| 503 / 504 `mailbox_unavailable` | The token could not be refreshed right now, or Graph did not answer |

## The compose dialog

The dialog (#75, `frontend/src/features/mail/compose/`) is opened with
`openComposeDialog({ contactId, templateId?, dealId? })` from the three record pages, a
row of the Kontaktpersoner table and the ⌘K command **Skriv e-post till…**. It has no
Send button.

A first email to a new company takes three dialogs in a row, without leaving the page:
**Nytt företag** has **Skapa och lägg till kontaktperson**, which opens **Ny
kontaktperson** with the company filled in, and that has **Skapa och skriv e-post**,
which opens the compose dialog for the new contact (it asks for an address first when
there is none). From a company, **Skriv e-post** goes straight to its only contact, asks
which one when there are several, and offers **Ny kontaktperson** (then the email) when
there is none. None of this sends anything: the last step is still the draft in the
member's own mail program, where they press Send (R1).

Two more endpoints serve the dialog (`src/crm/api/mail_compose.py`):

```
GET /api/o/{org_slug}/mail/compose/{contact_id}?deal_id=…
GET /api/o/{org_slug}/mail/preferences
PUT /api/o/{org_slug}/mail/preferences     {"default_open_method": "outlook_web" | "gmail" | "eml" | "mailto"}
```

- `mail/compose` returns everything the dialog shows for one contact in one read: the
  contact's addresses (**Till**), the other contacts at the same company (**Kopia**,
  never one marked "Kontakta inte"), the open deals of the contact or the company
  (**Koppla till affär**), the caller's mailbox in this organization (**Från**:
  `linked`, `needs_reauth` or `none`), drafts other members prepared for the contact in
  the last seven days (the warning **{namn} skapade ett utkast till den här kontakten
  …**) and the caller's **Öppna utkast i** choice. Because the server builds the lists,
  only records of the active organization can appear in a picker.
- `mail/preferences` is the member's own **Öppna utkast i** choice in this organization
  (table `membership_mail_preferences`, one row per organization and member, field
  history for the choice, audit action `mail_preference.open_method_changed`). The
  dialog's primary button follows it. Without a row the default is the provider the
  member last signed in with: **Gmail** after Google sign-in (#124), else Outlook.
- The dialog generates one `draft_id` per text and way of opening: clicking twice is
  idempotent, an edited text is a new draft.
- How the Outlook draft is opened in a new tab: [owa-links.md](owa-links.md).

## Idempotency

1. The row is inserted first, in the request's transaction: `pending` for Outlook,
   `created` for the fallbacks.
2. A repeated call with the same `draft_id` returns the stored result (200 instead of
   201) and creates nothing.
3. If the row is still `pending`, `failed` or `unknown` (a timeout: Graph may or may not
   have created the draft), the repeated call first looks the draft up in the Drafts
   folder by its correlation id and only creates it when nothing is found. A retry after a
   timeout therefore never gives two Outlook drafts.

The correlation id is stored twice in the Outlook draft: as the named extended property
`AlgamoCrmDraftId` (what the lookup filters on) and as the header `X-Algamo-CRM-Draft-Id`
(which travels with the message once it is sent). A Graph 401 triggers one token refresh
and one more try.

## The table

`email_drafts` is org-scoped with FORCE row-level security and composite foreign keys, so
a draft can never point at another organization's contact, company, deal or template.

| Status | Meaning |
|:--|:--|
| `pending` | The row exists, the Outlook draft is being created |
| `created` | The draft exists (or the fallback was handed to the member) |
| `failed` | Graph refused; `status_reason` says why |
| `unknown` | The call may or may not have reached Graph (timeout, 5xx) |
| `sent`, `deleted`, `abandoned` | Set by send detection (#81) |

Field history (R4) covers `status`, `status_reason`, `open_method` and `sent_at`. The
subject, the text and the addresses are never written to the history or the audit log;
the audit entry `email_draft.created` holds the contact, the template and the open method.

## Personal data

- Preparing a draft counts as activity on the contact (retention review, #117).
- A register extract (#115) includes the contact's drafts as `utkast.json`.
- A permanent erasure (#116) deletes the drafts prepared for the contact and any draft
  with one of their addresses as a recipient. The draft in the member's own mailbox is
  not touched: the member deletes it in Outlook.
- Merging two contacts or companies (#62) moves their drafts to the survivor.

## The .eml file

Built with the standard library only (`email.message.EmailMessage`), no mail-sending
library: `X-Unsent: 1`, `To` / `Cc` with display names, an RFC 2047-encoded subject,
`multipart/alternative` with a UTF-8 plain-text and HTML part (quoted-printable), and
`X-Algamo-CRM-Draft-Id`. No `From` and no `Date`: the mail client fills them in. The
download is named `utkast-{slug}.eml`.
