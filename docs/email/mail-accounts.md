# Mailbox connections

A mailbox belongs to a **user**, not to an organization (#67). Someone who is a member of several organizations consents once, the CRM holds one token, and one sync runs against the provider (Graph throttles per mailbox). What each organization receives from that mailbox is an explicit per-org link.

## Code

| Module | Role |
|:--|:--|
| `src/crm/mail/provider.py` | `MailProvider` protocol (connect, sync, drafts; **no send method**, R1) and its frozen dataclasses. |
| `src/crm/mail/registry.py` | `register_mail_provider(id, factory)` (Graph in #69), `get_mail_provider(id, settings)`. |
| `src/crm/mail/fake_provider.py` | In-memory provider with fictional mail; `MAIL_PROVIDER_MODE=fake` in development and tests (refused in production). |
| `src/crm/mail/repo/accounts.py` | The current user's mailboxes; `mail_sync_tx` for background jobs (system actor, source `email-sync`, shown as "E-postsynk"). |
| `src/crm/mail/repo/links.py` | Org links. Created only by the mailbox owner while an active member; admins list their organization's links (address, status, last sync) and never tokens. |
| `src/crm/mail/repo/credentials.py` | The only reader of the tokens: encrypted with the keyring (#108), bound to row and column, hard-deleted on disconnect. |

`tests/unit/test_mail_provider.py` holds the contract suite every provider must pass (`PROVIDER_FACTORIES`), and the check that no provider has an attribute that mentions sending.

## Tables (migration `mail_accounts`)

- `mail_accounts`: user-scoped (in `GLOBAL_TABLES` with the reason), RLS `user_id = app.user_id`, soft delete. One CRM user per provider account (`mailbox_connected_elsewhere`: "Den här brevlådan är redan ansluten av en annan användare.").
- `mail_account_org_links`: org-scoped like every business table (organization_id, FORCE RLS, field history as `mail_account_link`, soft delete).
- `mail_account_credentials`: user-scoped, RLS on `user_id`. The tokens are Fernet ciphertexts; the database never sees a key (no pgcrypto). `crm secrets-reencrypt` rotates them.
- A mailbox's status changes are written into the history of every organization the mailbox is linked to (`entity_type = 'mail_account'`, field `status`) by a definer trigger.
- `crm_mail_links_in_org()` returns the current organization's links with each mailbox's address, status and last sync, for its admins.

Addresses are stored lower-cased (like `users.email`) instead of as `citext`, so the migration needs no extension.

## Lifecycle: refresh, re-authentication, unlink, disconnect, offboarding (#70)

- **Tokens.** `crm.mail.tokens.get_valid_access_token` returns the access token while it has
  more than five minutes left. Otherwise exactly one caller refreshes it: the credentials row
  is locked (`FOR UPDATE`), the expiry is checked again, and the rotated access and refresh
  tokens replace the old ones. The API and the arq worker both use it.
- **Sign in again.** Microsoft's `invalid_grant` (AADSTS70008, 50173, 700082),
  `interaction_required` (50076, 50079) and revoked consent (65001) set `needs_reauth` with
  that reason, as the system actor (history: "E-postsynk"). Sync pauses, nothing is deleted,
  and the owner sees "Din Outlook-anslutning behöver förnyas …" in every organization the
  mailbox feeds. A refresh that comes back with a send scope sets `forbidden_scope` and
  stores nothing. Network errors and 5xx are retried three times; the status stays.
  There is no keep-alive refresh.
- **Sluta använda i {organisation}.** `POST /api/o/{slug}/mail/links/{id}/unlink`
  soft-removes that organization's link (owner only; anyone else gets 404). Audit
  `mail_account.unlinked`.
- **Koppla från Outlook.** `POST /api/o/{slug}/mail/account/disconnect`, in one
  transaction:
  - status `disconnected` (recorded in every linked organization's history);
  - every link removed, with `mail_account.disconnected` audited in each organization;
  - the account soft-deleted;
  - the credentials row hard-deleted (crypto-shredding).

  The page then links to the Microsoft pages where the user can remove the consent.
- **Member offboarding.** When a member is deactivated or leaves, only that organization's
  link is removed (audit reason `member_removed` or `member_left`). Messages stay with the
  organization. If the mailbox then feeds no organization, `crm_mail_offboard_shred` (a
  definer function, callable only for a departed member of the current organization)
  disconnects it and deletes the tokens.
- The optional "Ta även bort mina synkade e-postmeddelanden" checkbox arrives with the
  message tables (#77).

## Sync (#76)

- **Schedule.** The arq cron `mail_sync_tick` runs every 5 minutes. It asks
  `crm_mail_due_mailboxes()` for due mailboxes and enqueues one `mail_sync_mailbox` per
  mailbox with `_job_id = mail-sync:<id>`.
  - `crm_mail_due_mailboxes()` is the one cross-user read, ids only. It returns mailboxes
    that are active, not leased, have an active syncing link and are not throttled on every
    folder, oldest sync first.
  - A mailbox linked to several organizations is fetched once, and the ingestor gets every
    active link.
  - At most 3 mailboxes run at once per worker, with one Graph request at a time per
    mailbox.
- **Lease.** `mail_accounts.sync_locked_until` (now + 5 min) keeps two workers, or a
  restart, off the same mailbox.
- **Cursors.** `mail_sync_cursors` holds one row per mailbox and folder (`inbox`,
  `sentitems`). It is user-level and holds Graph cursor URLs only.
  - The first run lists the folder's delta filtered to the largest `backfill_days` of the
    linked organizations (org settings section `mail`, default 90).
  - The engine follows `@odata.nextLink`, stores it after every page, and keeps the
    `@odata.deltaLink` at the end.
  - A run that hits its 240 s budget resumes from the stored next link.
  - Stored links must point at `https://graph.microsoft.com`; anything else is never
    followed.
- **Errors.**
  - 410 / `SyncStateNotFound` / `resyncRequired` restarts the folder's initial sync.
  - 429/503 throttles every folder of the mailbox until `Retry-After`.
  - 401 forces one token refresh, then `needs_reauth`.
  - Five consecutive failures set `status_reason = 'sync_failing'`.
- **Backfill.** A link created after the mailbox's first sync (`backfill_status =
  'pending'`) gets a one-off plain listing of that organization's window, for that
  organization only, then `done`. If the run's budget ends first, the next run starts the
  listing again (ingestion is idempotent).
- **Ingestion seam.** `crm.mail.sync.ingest_port.MessageIngestor` (`ingest(account, links,
  messages, fetch_full)`, `removed(account, ids)`). Until #77 the default
  `CountingIngestor` stores nothing. `fetch_full` fetches a body (plain text, capped at
  100 000 characters) and headers at most once per run.
- **API.**
  - `POST /api/o/{slug}/mail/account/sync` ("Synka nu"): the caller's own mailbox, at most
    once a minute.
  - `PATCH /api/o/{slug}/mail/links/{id}` (`sync_enabled`, recorded in history).
  - The org setting at `/api/o/{slug}/settings/sections/mail`.
- **Logs** carry counts, durations and error codes only.
