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
