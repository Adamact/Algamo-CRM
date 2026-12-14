# Gmail mailboxes (#125)

For members who use Gmail or Google Workspace. **Inställningar → E-post → Gmail → Anslut
Gmail** connects the mailbox **read-only**: a sync every five minutes reads the sender,
recipients, subject and date of sent and received messages, so the CRM sees sends and
replies just as it does for Outlook ([send-detection.md](send-detection.md),
[reply-detection.md](reply-detection.md)). Drafts are unchanged: **Öppna i Gmail** still
opens the Gmail compose window by URL ([ADR 0004](../adr/0004-gmail-scopes.md)), and the
member presses Skicka.

The CRM never sends (R1, [never-send.md](never-send.md)) and never reads message content.
The card says so: "Älgamo CRM läser bara avsändare, mottagare, ämne och datum. Vi kan
aldrig skicka mejl eller läsa innehållet."

**Off by default.** The card appears only when `GMAIL_SYNC_ENABLED=true` and
`GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set ([secrets.md](../secrets.md)). Turn it
on once the owner has added `gmail.metadata` to the OAuth consent screen and chosen a
verification path ([ADR 0004](../adr/0004-gmail-scopes.md#verification-paths)).

## The scope

Exactly one: `https://www.googleapis.com/auth/gmail.metadata` (headers and labels, never a
body or an attachment). No sign-in scopes, no `gmail.readonly`, nothing that can send.

- The authorization URL (`crm.mail.google.oauth.authorization_url`) asks for that scope
  only, with `access_type=offline` and `prompt=consent` (a refresh token every time),
  `include_granted_scopes=false` (no scope granted to the sign-in client earlier is added),
  PKCE (S256) and a signed single-use `state` bound to a cookie scoped to
  `/api/mail/google` (purpose `connect_gmail`, `crm.auth.oauth_state`).
- Every token response, at connect and at each refresh, passes through
  `assert_granted_google_scopes` (`crm.mail.google.scopes`). A grant with any forbidden
  scope is **revoked at Google** and nothing is stored; the connect is audited as
  `mail_account.connect_refused` (reason `forbidden_scope`) and the card says "Kontot har
  behörigheter som Älgamo CRM inte får använda." A refresh that suddenly carries a
  forbidden scope is revoked too and the mailbox needs a new connection.
- A grant without `gmail.metadata` (the member unticked it on Google's consent screen) is
  revoked as well: "Google gav inte behörighet att läsa avsändare, mottagare och ämne."
- The Gmail client (`crm.mail.google.client`) checks every request before it leaves the
  process: `GET` only, `https://gmail.googleapis.com/gmail/v1/users/me/` and only
  `profile`, `messages`, `messages/<id>` and `history`. The shared mail HTTP client
  (`crm.mail.guards`) refuses any send path on top. Messages are fetched with
  `format=metadata` and a fixed header list.
- The R1 guardrail (`r1-gmail-api`) fails the build on the Gmail API host anywhere under
  `src/` outside `src/crm/mail/google/`.

## Connecting

1. **Anslut Gmail** goes to `GET /api/o/{slug}/mail/google/connect`, which redirects to
   Google's consent screen (with `login_hint` set to the member's address).
2. Google redirects back to `GET /api/mail/google/callback` (the same redirect URI for every
   organization; the organization travels in the signed state). The code is exchanged,
   the scopes are checked, and Gmail's `users/me/profile` gives the address.
3. The mailbox is stored like an Outlook one ([mail-accounts.md](mail-accounts.md)):
   `mail_accounts` (provider `google`, `provider_account_id` the Gmail address), tokens
   encrypted with Fernet in `mail_account_credentials`, a link to the organization the
   member connected from, an audit entry `mail_account.connected`.
4. The first sync is enqueued right away; the card shows "Gmail är anslutet: {adress}".

One Gmail mailbox per member: connecting a different Google account while one is connected
is refused ("Du har redan ett annat Gmail-konto anslutet"), and a Gmail address another
member already connected is refused as `mailbox_connected_elsewhere`. In another
organization the member sees "Använd i {organisation}" to link the same mailbox there.

**Återanslut** after an expired grant runs the same flow with the same Google account and
reactivates the mailbox; the sync starts again from the stored history position or, if
that is gone, with a new 30-day read.

### Disconnecting and leaving

**Koppla från Gmail** (with confirmation) revokes the refresh token at Google
(`oauth2.googleapis.com/revoke`), deletes the tokens and the sync state, unlinks every
organization and audits `mail_account.disconnected`. Messages already synced stay on the
contacts as history (the same as Outlook and IMAP; see [mail-accounts.md](mail-accounts.md)).
A member removed from an organization loses the link there; leaving the last one deletes
the tokens.

## The sync

`gmail_sync_tick` (every five minutes, [background-jobs.md](../background-jobs.md)) asks
`crm_gmail_due_mailboxes()` for active Google mailboxes with a syncing link whose backoff
has passed, oldest sync first, and enqueues `gmail_sync_mailbox` (job id
`gmail-sync:<mailbox>`, at most three at once). **Synka nu** on the card enqueues the same
job, at most once a minute per member (`429 sync_rate_limited`).

One run (`crm.mail.google.sync.sync_mailbox`) takes the mailbox lease
(`mail_accounts.sync_locked_until`, five minutes), gets a valid access token (refreshed
under a row lock, so two runs never refresh at once), then:

- **First sync** (no stored history id): records the current `historyId`, then lists
  `SENT` and `INBOX` newest first and stops at the first page older than **30 days** or at
  1,000 messages.
- **Incremental**: `users.history.list` from the stored `historyId` (types `messageAdded`
  and `labelAdded`), up to 2,000 messages a run; a longer backlog resumes from the last
  history record next run.
- **Expired history** (Google answers 404 for an old `historyId`): the state turns
  `resyncing` and the run does the 30-day read again. Messages already stored are found
  by their Gmail id and not duplicated.

Each message is read with `format=metadata` (five in parallel) and converted by
`crm.mail.google.messages.to_provider_message`:

- `SENT` → Skickat (`sentitems`), else `INBOX` → Inkorgen. Drafts, spam, trash and chats,
  and messages with neither label, are skipped.
- The conversation key is the thread's RFC root Message-ID (first `References`, else
  `In-Reply-To`, else its own), the same as IMAP, not Gmail's `threadId`: it is identical
  in every member's mailbox and provider, so a reply that reaches a colleague's Outlook
  still finds the outreach of a Gmail send.
- No body is stored: `body_text` is empty and Google's `snippet` is dropped.
- A sent message is dated by Gmail's `internalDate` (when Gmail accepted it); a received
  one by its Date header.

The messages then go through the shared pipeline (`MailMessageIngestor`): organization
matching, the exclusion lists, send detection (#81) and reply detection (#82). Field
history and timeline entries show **Gmail-synk** (source `gmail_sync`); outreach events have
source `gmail`.

### After "Öppna i Gmail"

Once the member's Gmail mailbox is linked, syncing here and has synced once, the compose
dialog (and the follow-up queue) no longer asks **Har du skickat mejlet?** after **Öppna
i Gmail**: it waits for the send to show up in Skickat, asking for a Gmail sync now and
then, and still offers "Markera som skickat". The draft has status `created`, so send
detection matches the Gmail send by recipient, normalized subject and time (the
heuristic in [send-detection.md](send-detection.md)) and starts the follow-up timer. A
mail sent from Gmail without a CRM draft follows the organization setting
**Räkna även e-post som skickats direkt från Outlook**, like an Outlook send.

### Errors and backoff

The sync state lives in `gmail_sync_states` (one row per mailbox, readable only by its
owner): `history_id`, `status` (`pending`, `ok`, `resyncing`, `failed`, `auth_failed`),
`failure_count`, `retry_after` and a short `last_error` code (never Google's text).

| Google says | What happens |
|:--|:--|
| 401 | One forced token refresh per run, then the call is retried |
| 429, or 403 with a rate-limit reason | `failed`, `retry_after` = the larger of Retry-After and the backoff (5 min, doubling, at most 6 h) |
| 5xx, network | `failed`, the same backoff |
| refresh refused (`invalid_grant`) | the mailbox turns `needs_reauth` ("Gmail-anslutningen har gått ut" with **Återanslut** on the card and as a banner); `auth_failed`, no retries until reconnected |
| 404 on a message | the message is gone; skipped |
| 404 on history | expired history: the 30-day read again |

After five failures in a row the mailbox is marked `sync_failing` and the card says
"Synkningen misslyckades – försöker igen {tid}". The first run that works clears it.
Logs carry ids, counts and codes only: never a token, an address or a subject.

## Limits

- No body, so a contact is never marked "Informerad om behandlingen" from a sent email;
  the card says so.
- Labels other than `SENT` and `INBOX` (for example messages archived straight past the
  inbox by a filter) are not synced.
- The 30-day window and the 1,000-message cap apply to the first read and to a resync.
- **Ta bort synkade mejl** is not offered, as for Outlook and IMAP: the history stays.

## Development and tests

Nothing talks to Google in tests. `tests/integration/gmail_fake.py` is an in-memory Google
(token endpoint, revoke, profile, messages list and metadata, history) installed with
`crm.mail.google.client.use_transport`.

- `tests/unit/test_gmail_metadata.py`: the request guard, error codes, message
  conversion, the authorization URL, the scope checks on refresh, the backoff.
- `tests/integration/test_gmail_sync.py`: connect, a refused grant, the first sync, a
  Gmail send and reply through send and reply detection, auto-replies, expired history,
  a message shared by two members, rate limits and an expired grant, the single-flight
  refresh, Synka nu, the tick, disconnecting, no secrets in logs.
- `tests/integration/test_gmail_isolation.py`: a mailbox linked in one organization never
  reaches another, and removing the member unlinks it.

To try the card locally, set `GMAIL_SYNC_ENABLED=true` with any fictional
`GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`: the card and the redirect to Google work, the
callback needs a real Google test project (see the spike steps in ADR 0004 for how to
make one).
