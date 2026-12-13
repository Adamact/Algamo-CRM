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
  There is no keep-alive refresh. An active mailbox with no stored tokens at all (a seeded
  demo mailbox, a restore without the credentials table) gets `needs_reauth` /
  `credentials_missing` the first time a token is asked for, instead of a 404.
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
  link is removed (audit reason `member_removed`, `member_left`, or `member_access_ended`
  when the membership's end date passed, #32). Messages stay with the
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

## Stored email (#77)

The sync hands each page to `crm.mail.ingest.ingestor.MailMessageIngestor`, which decides
**per linked organization** with that organization's own data.

- **Tables** (all org-scoped, FORCE RLS):
  - `email_messages`: one row per email per organization, deduplicated on
    `internetMessageId` or `provider:<id>`. The body is plain text only, at most 100 000
    characters.
  - `email_message_sources`: one row per mailbox that saw it.
  - `email_participants`: role, address, and contact / company / member links. Composite
    foreign keys keep links inside the organization.
  - History records flags and links, never subjects or bodies.
- **Matching** (`crm.mail.ingest.matcher`, pure):
  - Addresses are trimmed, lower-cased and have IDN domains in ASCII; plus-addressing is
    kept.
  - Members are tagged, never treated as contacts.
  - Contacts match on any of their emails.
  - Companies match on their domain or a parent domain, unless the org turned off
    `match_company_domain` (settings section `mail`, default on).
  - Free-mail domains (`crm.mail.free_email_domains`) never match a company.
- **Direction:** a message in Sent Items is outbound. So is one whose From is the
  mailbox's own address in any other folder (a sent message filed away), except the
  inbox and junk folders, where mail arrives and From can be forged: there it is inbound,
  so a forged message never shows as the member's own or marks a draft as sent (#81).
  History search names those folders by alias, as the delta sync does.
- **Store or skip:**
  - Drafts are skipped. Exclusions (#78, seam `hooks.register_exclusion`) skip too.
  - A message is stored when a non-member participant matched a contact or company, or
    when it is an inbound continuation of a conversation with an outbound message already
    stored from the same mailbox (`matched_by='conversation'`, which catches replies from
    new addresses and bounces).
  - Otherwise **nothing** is written for that organization.
- **Writes:** bodies and headers are fetched once per message even when several
  organizations store it. Each organization is written in its own transaction. After
  storing, `hooks.register_post_ingest` hooks run (#81, #82).

## Addresses that are never synced (#78)

- `email_exclusions` (org-scoped, history) holds `namn@domän.se` or `@domän.se` (subdomains
  included), normalized like #77.
  - A **personal** exclusion (`user_id` set) applies to that user's mailbox in that org.
  - An **organization-wide** one (`user_id` null) applies to every mailbox in the org;
    only admins (`org.settings.update`) can add or remove those.
  - The user's own login and mailbox addresses cannot be excluded.
- `crm.mail.exclusions.is_excluded` is registered into the ingestor's seam, so the sync and
  the per-address backfill (#79) both honour exclusions.
- **Adding an exclusion purges what is stored.** `POST /mail/exclusions/dry-run` gives the
  count for the confirmation. The `mail_purge` worker job then calls
  `crm_mail_purge_exclusion()` in batches of 500.
  - It is a definer function that can only delete what that live exclusion covers in the
    current org.
  - Personal: that user's sources, and a message only when no other mailbox has it.
  - Organization-wide: the matching messages.
  - Progress is stored on the exclusion (`purge_status`, `purged_count`). The job ends with
    one audit entry `email_message.purged` (pattern, scope, count; no content).
  - This is the privacy-erasure exception to R4.
- **Removing an exclusion** soft-deletes it (audit `email_exclusion.removed`). Nothing is
  re-imported automatically.

## Extra folders (#83)

Outlook rules often move replies into folders such as **Kunder**. Under **Synka även dessa
mappar**, a user picks up to 10 extra folders to sync.

- The selection is a property of the mailbox: `mail_accounts.extra_folders` (id and name).
  Every change is recorded in the history of each linked organization, with the user as
  actor.
- Each selected folder gets a `mail_sync_cursors` row, and the engine syncs it like Inbox
  and Sent Items. Moving a message between synced folders keeps its immutable id, so it
  stays one message (#77 dedupe).
- `GET/PUT /api/o/{slug}/mail/folders` read the tree live through
  `MailProvider.list_folders` with the user's own token; it is never cached.
  - Inbox and Sent Items are locked on.
  - Deleted Items and Junk Email are hidden.
  - Saving queues a sync of the mailbox.
- A selected folder that answers 404 (deleted in Outlook) is marked `missing`: the mail sync
  appears in history as the actor, and the folder's cursor is removed. The page shows
  "Mappen {namn} finns inte längre och synkas inte" until the user saves the selection
  again.
