# IMAP mailboxes (#126)

For members whose email is neither Microsoft 365 nor Google: a Swedish web host such as
one.com, Loopia or Binero, or any other provider that offers IMAP. **Inställningar → E-post
→ Anslut via IMAP** connects the mailbox; drafts go to its Drafts folder and a poll every
ten minutes reads message headers so the CRM sees sends and replies, exactly as it does for
Outlook.

The CRM never sends (R1, [never-send.md](never-send.md)). **There is no SMTP**: no SMTP
host, port or password is asked for, stored or used, and the guardrail `r1-smtp` fails the
build on `smtplib`, `aiosmtplib` or an `SMTP(` client anywhere in the code. The card says
so: "Vi använder aldrig SMTP och kan inte skicka mejl åt dig."

## Connecting

The form: **E-postadress**, **IMAP-server**, **Port** (993), **Användarnamn**, **Lösenord
eller applösenord**. Saving runs a connection test before anything is stored
(`crm.mail.imap.service.connect_mailbox`):

1. the host is normalised (IDN to ASCII; never a URL or `host:port`) and resolved; every
   address must be public (the SSRF check of webhooks, `crm.webhooks.ssrf`), and the
   connection goes to the checked addresses in the resolver's order (the system's RFC 6724
   preference, so a worker without IPv6 is not sent to an IPv6 address first), on to the
   next when one cannot be reached, with the host name for TLS;
2. **implicit TLS**, verified against the public CAs with the host name (no STARTTLS, no
   plain text);
3. `LOGIN` (a non-ASCII password is sent as a UTF-8 literal), `LIST`;
4. the **Drafts folder**: the RFC 6154 SPECIAL-USE attribute `\Drafts` when the server has
   it, else the names "Drafts", "Utkast", "INBOX.Drafts", "INBOX/Drafts". Without one the
   answer is 409 `imap_drafts_folder_required` with the folders a draft may go to, and the
   member chooses ("Vi hittade ingen mapp för utkast"; nothing is preselected). Never
   offered, and refused if sent anyway (`crm.mail.imap.folders.fit_for_drafts`): the
   inbox, the folders marked `\Sent`, `\Trash`, `\Junk`, `\All` or `\Flagged`, the
   usual names of Sent, Trash and Junk folders, and outboxes ("Outbox", "Utkorg",
   "Utkorgen", "Postausgang"): some servers (Courier-IMAP's outbox) send whatever is put
   in their outbox folder, which would send a CRM draft without the member pressing
   Skicka (R1). The Sent folder: `\Sent`, else "Sent",
   "Skickat", "Skickade objekt", "INBOX.Sent", "Sent Items" (remembered by the poll).

Folder names are IMAP modified UTF-7 on the wire ("Skr&AOQ-ppost") and decoded for people
("Skräppost"): `crm.mail.imap.utf7`.

| Error code | Shown |
| --- | --- |
| `imap_auth_failed` | Kunde inte logga in – kontrollera användarnamn och lösenord |
| `imap_unreachable` (`details.port`) | Servern svarar inte på port 993 |
| `imap_tls_failed` | Servern har inget giltigt certifikat för krypterad anslutning … |
| `imap_host_not_found` | Servern hittades inte … |
| `imap_host_not_allowed` | Servernamnet pekar på en intern adress … |
| `imap_protocol` | Servern svarade inte som en IMAP-server … |
| `mailbox_connected_elsewhere` | Another CRM user already connected this mailbox |
| `mailbox_busy` (409) | Brevlådan synkas just nu. Vänta en stund och försök igen. |

Connecting and "Uppdatera lösenord" share the rate limit `imap_connect` (10 per 15 minutes
per user, [rate-limits.md](../security/rate-limits.md)), so the CRM cannot be used to try
passwords against a mailbox.

### What is stored

- `mail_accounts` with `provider = 'imap'`: the address, `imap_host`, `imap_port`,
  `imap_username`, `imap_drafts_folder`, `imap_sent_folder`. `provider_account_id` is
  `username@host:port`, so one mailbox can be connected by one CRM user only.
- `mail_account_credentials.password_enc`: the password, encrypted with the token keyring
  (`TOKEN_ENCRYPTION_KEYS`, bound to the row and column, re-encrypted by `crm reencrypt`,
  [secrets.md](../secrets.md)). Never logged, never in an error, never in an answer: the
  card has no password field. The OAuth token columns are empty for an IMAP mailbox.
- `imap_sync_states`: per mailbox and folder (`inbox`, `sentitems`) the UIDVALIDITY, the
  last UID read, the status and the backoff. User-level like `mail_sync_cursors` (RLS on
  the owner), deleted with the mailbox.

Audit: `mail_account.connected` (metadata `email_address`, `provider: imap`, `host`),
`mail_account.password_updated`, `mail_account.linked`, `mail_account.disconnected`, and
`mail_account.unlinked` with `reason: member_removed` when a member leaves.

### A refused password

When the server refuses the stored password (the poll or a draft), the mailbox becomes
`needs_reauth` (`status_reason: imap_auth_failed`, `auth_failed_at`) and every page shows
the banner "IMAP-inloggningen misslyckades – uppdatera lösenordet". "Uppdatera lösenord"
tests the new password with a login before storing it; the mailbox is active again.

### Disconnecting and leaving

"Koppla från IMAP" is the shared disconnect (`crm.mail.disconnect_service`, provider
`imap`): every organization's link is removed with an audit entry, the mailbox is
soft-deleted, the password row is deleted (crypto-shredding) and the poll state goes.
Drafts already in the member's Drafts folder stay there. A member removed from their last
organization the mailbox feeds loses the link and the password the same way as for
Outlook (`crm.mail.offboarding`).

## Drafts

`ImapProvider.create_draft` (`crm.mail.providers.imap`) builds a whole RFC 5322 message
with the standard library (`crm.mail.mime.build_draft_message`): UTF-8, encoded headers
for å/ä/ö in names and the subject, a plain-text and HTML alternative, the attachments
(the quote PDF, #122), a generated `Message-ID` (stored on the draft row as
`internet_message_id`) and `X-Algamo-CRM-Draft-Id`. It is `APPEND`ed to the Drafts folder
with the flags `\Draft \Seen`; with UIDPLUS the row's `provider_message_id` is
`imap:drafts:<UIDVALIDITY>:<UID>`. A retry after a timeout first searches the Drafts
folder for the correlation header, so a draft is never appended twice.

The draft's `open_method` is `imap_draft`. A request for `outlook_web` ("Skapa utkast i
din e-post") becomes `imap_draft` when the member's mailbox in the organization is an IMAP
one (an Outlook mailbox wins when both are linked). The answer has `kind:
server_draft_no_link`: IMAP has no link to a draft, so the UI says **"Utkastet ligger i
mappen Utkast i ditt e-postprogram – öppna det där och tryck Skicka"**, with the mailto
link "Öppna som nytt mejl i stället" as a way out. Some mail programs show a new draft only
after the folder is refreshed; the card and the compose dialog say so. The same holds for
"Öppna utkast" on a follow-up and "Förbered e-post" on a quote. Utskick (#144) stay
Outlook-only.

The member's own signature is not added: the draft is made by the CRM, not by their mail
program.

## The poll: sent and replies

`imap_sync_tick` (cron every 10 minutes, heartbeat `imap_sync`) asks
`crm_imap_due_mailboxes()` for active IMAP mailboxes with a syncing link whose folders are
not all backing off, oldest poll first, and enqueues `imap_sync_mailbox` per mailbox (job
id `imap-sync:<mailbox>`, at most three at once per worker). "Synka nu" on the card
enqueues the same job, at most once a minute. See
[background-jobs.md](../background-jobs.md).

### One connection per mailbox

Mail hosts limit connections per account, so every IMAP session of a mailbox — the poll,
a draft (with its look-up on a retry), "Uppdatera lösenord" and a reconnect's test — runs
under one Redis lock (`crm.mail.imap.lock`, `crm:imap:lock:<id>`, 5 minutes, released
only by its holder). The poll skips a mailbox that is busy (`locked`, the next tick polls
it). A draft or a password test waits up to 15 seconds for a running poll; still busy, a
draft is `failed` (`mailbox_busy`, 503 `mailbox_unavailable`, "Försök igen") and the
password test answers 409 `mailbox_busy`. If Redis cannot be reached from the API, a
draft goes ahead without the lock (logged): the poll needs that Redis too.

The lock outlives the session. Each session has a hard budget (60 seconds, the poll 240)
after which a watchdog shuts its socket, however slowly the server answers, and the name
lookup is limited to 30 seconds; together they stay under the lock's 5 minutes. A holder
that is cancelled (arq's job timeout cancels the task, not the IMAP thread) never releases
the lock: it expires after the thread has certainly ended.

### One poll

One poll (`crm.mail.imap.sync.poll_mailbox`):

1. the mailbox's lock (above): one IMAP connection per account at a time;
2. connect, then for the inbox and the Sent folder: `EXAMINE` (read-only), compare
   UIDVALIDITY, `UID SEARCH` the new UIDs (the first poll, and any UIDVALIDITY change:
   `SINCE` 30 days ago), `UID FETCH` **header fields only**
   (`BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID IN-REPLY-TO REFERENCES
   AUTO-SUBMITTED ...)]`), at most 500 per folder and poll; log out;
3. the headers become provider-neutral messages (`crm.mail.imap.messages`) with ids
   `imap:<folder>:<Message-ID>`: a message read again after a rescan is the same row, so a
   rescan never duplicates anything;
4. they go through the **same ingest as Microsoft Graph** (#77): matching against each
   linked organization's contacts, exclusions and the GDPR suppression list; then the
   post-ingest hooks:
   - **send detection** (#81, [send-detection.md](send-detection.md)): the sent copy's
     `Message-ID`, `X-Algamo-CRM-Draft-Id`, or — for mail programs that make a new
     message when sending — the same recipient and normalised subject within seven days;
   - **reply detection** (#82, [reply-detection.md](reply-detection.md)): In-Reply-To and
     References through the thread root, or any message from the contact after the
     outreach (the organization's setting **Räkna alla senare mejl från kontakten som
     svar**, `mail.count_any_message_as_reply`, on by default; off, only an answer in the
     thread counts). `Auto-Submitted` (and the other auto-reply markers) is an auto-reply, never
     an answer.

   Outreach events have `source = 'imap'`; history entries show the actor **IMAP-synk**
   (`source = 'imap_sync'`). A reply closes the follow-up, so the contact leaves "Följ upp
   idag".
5. the folder state is stored; the mailbox's `last_synced_at` ("Senast synkad {tid}")
   once every folder answered and none is failing (a folder skipped because it is still
   backing off keeps "Synkningen misslyckas").

**Bodies are never fetched or stored**: `body_text` is null and `body_preview` empty for
every IMAP message. The record's e-post tab shows sender, recipients, subject and time.

**"Informerad om behandlingen" is never set by an IMAP send.** Send detection sets the
date (GDPR art. 14, #112) only when the sent body still has the organization's privacy
notice link, and an IMAP sent copy has no body. The CRM's own draft text is not used
instead: the member may have removed the link before pressing Skicka. The card says so
("Vi läser aldrig innehållet i dina skickade mejl …"); the member marks the contact by
hand.

Failures back off per folder (5, 10, 20 … minutes, at most 6 hours); after five in a row
the mailbox shows "Synkningen misslyckas just nu". A refused password stops the poll until
the member updates it. Logs carry counts, durations and error codes only.

Until the first successful poll the compose dialog asks **"Har du skickat mejlet?"** after
a draft (the manual fallback, #81); after that it waits for the poll instead.

## Limits

- No IMAP IDLE, no CalDAV, no message bodies, no folder sync beyond the inbox and Sent.
- STARTTLS and plain IMAP (port 143) are not supported: implicit TLS only.
- The client sends only `CAPABILITY`, `LOGIN`, `LIST`, `EXAMINE`, `UID SEARCH`,
  `UID FETCH`, `APPEND`, `NOOP` and `LOGOUT`; anything else, `UID STORE`, `UID MOVE`,
  `UID COPY` and `UID EXPUNGE` included, raises in the connection itself before it
  reaches the socket (`crm.mail.imap.client.ALLOWED_COMMANDS`, `ALLOWED_UID_COMMANDS`).

## Development and tests

GreenMail is the local IMAP server: `docker compose up -d greenmail` (IMAPS on
127.0.0.1:3993, its user API on 127.0.0.1:3880; fictional users only). Its certificate is
self-signed and names no host, so development and tests set `IMAP_PINNED_CERT_FILE` (the
certificate to trust, host name not checked) and `IMAP_ALLOW_PRIVATE_HOSTS=true`. Both are
refused when `APP_ENV=production`. The integration tests (`tests/integration/
test_imap_provider.py`, `test_imap_isolation.py`) fetch the certificate themselves and skip
when GreenMail is not running, except in CI (`CRM_REQUIRE_GREENMAIL=1`), where GreenMail is
a service container of every integration shard. See [testing.md](../testing.md).
