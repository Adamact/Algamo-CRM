# Secrets and configuration

All configuration comes from environment variables, validated at startup by
`crm.core.config.Settings` (`get_settings()`). A missing or invalid setting stops the API
immediately with a message that names the variable and never prints its value. No other
module reads the environment (ruff `banned-api` rejects `os.environ` / `os.getenv`).

The full list of settings, with dummy values, is [`.env.example`](../.env.example).
`scripts/check_env_example.py` fails when `Settings` and `.env.example` drift apart.

The frontend has no secret configuration. Anything the UI needs to know (for example the
environment, to show a test banner) comes from the API.

## Where secrets live

| Place | File | Who can read it |
|:--|:--|:--|
| Local development | `.env` in the repo root (copied from `.env.example`, git-ignored) | You |
| Production server | `/etc/crm/crm.env`, mode `0640`, owner `root:crm` | root and the `crm` service user |
| GitHub Actions | none: CI uses dummy, non-secret values in the workflow file | n/a |
| Repository | never | n/a |

The systemd units load `/etc/crm/crm.env` with `EnvironmentFile=` (set up during
provisioning, #12).

## Inventory

One row per secret. Storage: **env** = `/etc/crm/crm.env` (mode `0640 root:crm`, read by systemd `EnvironmentFile=` and by `deploy/deploy.sh`); **staging env** = `/etc/crm-staging/crm-staging.env` (its own values, never production's); **OFF** = the operator's offline copy: an encrypted USB stick kept away from the server (and a printed copy of the age identity). No password manager or other cloud service holds operator secrets (owner's decision, 2026-12-10, #113). Every server secret is also kept in OFF so a lost server can be rebuilt: update OFF after every change.

| Secret | Purpose | Stored | Expires | Rotation | Blast radius if leaked |
|:--|:--|:--|:--|:--|:--|
| `DATABASE_URL` (`crm_app` password) | Runtime role of API and worker; no superuser, no BYPASSRLS | env, OFF | No | `ALTER ROLE crm_app PASSWORD '…'`, update env, restart `crm-api` and `crm-worker` | Read/write of all CRM data through RLS, from the server only (pg_hba: localhost) |
| `MIGRATION_DATABASE_URL` (`crm_owner` password) | Schema owner: migrations and `db-seed` | env, OFF | No | As above for `crm_owner` | Full control of the CRM schema and data, from the server only |
| `crm_backup` password (`PGPASSWORD`) | Backup role (BYPASSRLS, read-only) (#13) | `/etc/crm/backup.env` (`0640 root:crm-backup`), OFF | No | `ALTER ROLE crm_backup PASSWORD '…'`, update `backup.env` | Read of all CRM data, from the server only |
| Read-only role password | Reporting / support role (#106) | env, OFF | No | As above | Read of CRM data |
| `REDIS_URL` (CRM ACL user password) | Job queue and heartbeat | env, OFF | No | `ACL SETUSER crm >new <old`, update env, restart, then remove the old password | Read/write of `crm:*` keys only (job ids, no personal data); from the server only |
| `SESSION_SECRET` | HMAC key: OAuth state signatures (#7), login-throttle email/IP-prefix hashes and account locks (#8, #107), invite tokens (#25) | env, OFF | No | Replace and restart. Pending Microsoft sign-ins fail once (users retry), throttle counters start over, outstanding invite links stop working: announce it | Forged OAuth states (still need the browser cookie and Microsoft), forged invite links; email/IP hashes can be brute-forced |
| `GDPR_SUPPRESSION_KEY` | Key of the GDPR suppression list (#116): addresses of erased people are stored only as HMACs keyed from it, per organization. Optional for running the app; until it is set, permanent erasure and erasure replay are refused in staging and production (at least 32 characters when set) | env, OFF | No | Rotating means re-hashing: the plain addresses are gone, so keep the old key until every suppression has been re-created from the erasure journal's hashes under a migration plan ([gdpr.md](security/gdpr.md)). Do not rotate casually | An attacker with the key and a database dump could test whether a known address was erased |
| `TOKEN_ENCRYPTION_KEYS` | Fernet keyring for mailbox OAuth tokens and inbound form secrets (#123) at rest, newest first (#108) | env, OFF | No | Prepend a new key, restart `crm-api` and `crm-worker`, run `crm secrets-reencrypt` (#108), remove the old key, restart. Users stay signed in and mailbox connections keep working. Rehearse once on staging when #108 has landed; date: _not yet_ | Together with a database dump: every connected mailbox (read and create drafts), and forged website form submissions (leads, never e-mail) |
| `MICROSOFT_CLIENT_SECRET` (production) | Entra app registration (#7) | env, OFF | Yes, max 24 months: expiry date in [operations.md](operations.md#expiring-credentials), calendar reminder 30 days before | [operations.md](operations.md#microsoft-client-secret); consider a certificate credential later | Impersonating the app towards Microsoft (still needs a user's consent and sign-in) |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client for "Logga in med Google" (#124) and, with `GMAIL_SYNC_ENABLED`, "Anslut Gmail" (#125, `gmail.metadata` only); never a Gmail scope that can send ([ADR 0004](adr/0004-gmail-scopes.md)) | env, OFF | No, unless deleted in the Google Cloud console | Add a second secret to the OAuth client in the Google Cloud console, replace it in the env, restart `crm-api`, then delete the old secret | Impersonating the app towards Google's sign-in (still needs a user's consent and sign-in; the app holds no Google token) |
| `FORTNOX_CLIENT_SECRET` | The CRM's own Fortnox integration (#129, [fortnox.md](integrations/fortnox.md)); production only, never shared with another Älgamo product | env, OFF | Per the Developer Portal | Create a new secret in the Fortnox Developer Portal, replace it in the env, restart `crm-api` and `crm-worker`; the stored tokens keep working | Together with a stored refresh token: reading Älgamo's Fortnox customers, invoices and articles (the CRM's code never writes, but the scopes allow it) |
| `MICROSOFT_CLIENT_SECRET` (staging) | Staging's own app registration (#104) | staging env, OFF | As above | As above | As above, for staging only |
| `SEED_USER_PASSWORD` (staging) | Password of the fictional seeded users | staging env | No | Change and re-run `crm db-seed --reset` on staging | Staging only, fictional data |
| Staging gate (`STAGING_GATE_SECRET`, and `/etc/nginx/crm-staging-gate.conf`) | nginx sends it as `X-CRM-Staging-Gate` behind basic auth; staging's test login refuses requests without it, so a process on the server cannot skip basic auth by calling `127.0.0.1:8101` | staging env and the nginx include (`0600 root:root`), both written by `provision.sh crm-staging` | No | Delete the include and the env line, run `provision.sh crm-staging` again, restart `crm-staging-api` | Only together with host access: test login on staging (fictional data) |
| Staging basic auth (`/etc/nginx/crm-staging.htpasswd`, and `STAGING_BASIC_AUTH` = the smoke user's `user:password`) | nginx basic auth in front of staging and its test login (#104); `deploy.sh` reads `STAGING_BASIC_AUTH` for the header check and the smoke test, the app ignores it | htpasswd (hashes only, `0640 root:www-data`), staging env, OFF | No | Replace the user's line in the htpasswd file ([environments.md](ops/environments.md#access-control-basic-auth)), reload nginx; for the smoke user also update the staging env | Access to staging's fictional data and its test login (sign in as any seeded user) |
| `GDPR_SUPPRESSION_KEY` | Keyed hashes of erased people's identifiers (#116) | env, OFF | No | Must not change without re-hashing the suppression list (#116) | Erased identifiers become guessable by hash |
| age recipient (`age1…`) | Public key the backups are encrypted to (#13) | `/etc/crm/backup.env` | No | New `age-keygen` pair; new backups use it, keep the old identity for old backups | None: it is public |
| Backup heartbeat URL (`BACKUP_HEARTBEAT_URL`) | Pinged after a complete backup run; the monitor alerts when it stays away (#110) | `/etc/crm/backup.env`, OFF | No | New check in the monitor, update `backup.env` | Someone could silence a missed-backup alert |
| age identity (`AGE-SECRET-KEY-1…`) | Decrypts the backups | **Offline only**: OFF and a printed copy, never on the server | No | As above | Together with Storage Box access: every backup |
| Storage Box SSH key | Upload and prune backups (#13) | `/etc/crm-backup/ssh_key` (`0600 crm-backup`) | No | New key pair, add to the sub-account, remove the old one | Read/delete of encrypted backups (deletion is the risk; #110 adds protected snapshots) |
| Uptime-monitor heartbeat URLs | Worker and backup heartbeats (#105) | env | No | Regenerate in the monitor, update env | False "all good" heartbeats |

## Keyring

Secrets the CRM must store are encrypted at rest with one shared keyring (`src/crm/security/keyring.py`, #108). These include Microsoft refresh tokens for connected mailboxes (#67), and later API keys, webhook secrets and integration credentials. A database dump or backup alone then reveals no mailbox.

- **How it works:** `TOKEN_ENCRYPTION_KEYS` is a comma-separated list of Fernet keys, newest first. Encryption uses the newest key; decryption tries them all. Each value is bound to its row and column (`<table>:<row id>:<column>`), so a ciphertext copied elsewhere cannot be decrypted. A new encrypted column is registered with one line, `register_encrypted_column(table, id_column, column, scope=...)`, and must be listed in its table's history `exclude` (tests call `history_exclusion_problems`).
- **Required:** the API and worker refuse to start in `production` and `staging` without valid keys. The error names the variable, never a value. Development and test may run without keys until an encrypted column is used.
- **Generate a key on the server, never anywhere else**, and put it straight into the env file and the offline copy (OFF):

  ```sh
  sudo -u crm /var/www/crm/app/.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```

- **Rotation:**
  1. Prepend the new key (`TOKEN_ENCRYPTION_KEYS=<new>,<old>`) and restart `crm-api` and `crm-worker`.
  2. Run `crm secrets-reencrypt`. Use `--dry-run` first for counts only. It works through every registered column in batches of 500 as `crm_app` with RLS (organization by organization, user by user). It skips rows a token refresh holds (`SKIP LOCKED`) and rows already on the new key, so running it again is safe and resumes where it stopped. It writes one `security.reencrypt` audit row with counts.
  3. When it reports `rotated 0` and `failed 0` for every column, remove the old key and restart again.
  Nobody is signed out and no mailbox is disconnected. `failed` counts values that no configured key can decrypt or that belong to another row; they are left unchanged for investigation.
- **All keys lost:** the encrypted values cannot be recovered. Users reconnect their mailboxes and other integrations are set up again. No CRM data (customers, deals, history) is lost.

## Non-secret settings

Kept out of code anyway, so environments differ only by their env file. `scripts/check_env_documented.py` (CI) fails when a field of `Settings` is documented in neither table.

| Setting | Purpose |
|:--|:--|
| `APP_ENV` | `development`, `test`, `staging` or `production`; production refuses unsafe settings (test login, console logs, http base URL) |
| `APP_BASE_URL` | Public origin, e.g. `https://crm.algamo.se`: redirect URIs, CSRF origin check, cookie security |
| `DATABASE_POOL_MAX_SIZE` | Connections of the API's pool (default 8; the worker uses at most 4); below `crm_app`'s connection limit of 30 |
| `MICROSOFT_CLIENT_ID` | Entra app registration id (#7) |
| `FORTNOX_CLIENT_ID` | Client id of the CRM's Fortnox integration (#129, [fortnox.md](integrations/fortnox.md)); unset, "Anslut Fortnox" answers `not_configured` |
| `MICROSOFT_AUTHORITY` | `https://login.microsoftonline.com/common` |
| `GOOGLE_CLIENT_ID` | Google OAuth client id for "Logga in med Google" (#124); unset, the button is not shown |
| `MCP_ALLOWED_REDIRECT_URIS` | The Claude connector (#391, [claude-connector.md](integrations/claude-connector.md)): the only OAuth redirect URIs an MCP client may register and be sent back to, comma-separated exact `https://` URLs. Default: Claude's callbacks, `https://claude.ai/api/mcp/auth_callback` and `https://claude.com/api/mcp/auth_callback`. Development also allows loopback URIs |
| `GMAIL_SYNC_ENABLED` | `true` offers "Anslut Gmail" (#125, [gmail.md](email/gmail.md)): the read-only `gmail.metadata` sync with the same Google client. Default `false`; set it only once `gmail.metadata` is on the consent screen and a verification path is chosen ([ADR 0004](adr/0004-gmail-scopes.md)) |
| `PRIVACY_POLICY_URL` | Public privacy notice, quoted in the admin consent message members give their IT department (#71, [admin-consent.md](email/admin-consent.md)); the line is left out while unset |
| `ESP_WEBHOOK_ALLOWED_NETWORKS` | ESP webhooks (#142, [esp-webhooks.md](newsletter/esp-webhooks.md)): comma-separated CIDRs the ESP posts from (Brevo's published ranges). Empty: any address; the per-connection bearer token still authenticates every request |
| `ENABLE_TEST_LOGIN` | Test-only login shortcut; never in production |
| `CRM_FILES_DIR` | Directory of uploaded files (#122: quote PDFs), each encrypted with its own key stored encrypted in the database; default `/var/lib/crm/files` (provision.sh sets `/var/lib/<instance>/files`), mode 0700 for the app, readable by `crm-backup` through an ACL. Backed up by every backup run |
| `GDPR_JOURNAL_DIR` | Directory of the GDPR erasure journal (#116); default `/var/lib/crm/gdpr-journal`, writable by the app and readable by `crm-backup`, which uploads it encrypted (#110) |
| `PRODUCTION_DB_NAME` | Name of the production database; `crm db-seed` refuses it |
| `PLATFORM_ADMIN_USER_IDS` | Security-relevant: comma-separated `users.id` of the platform admins, who may create organizations but see no data without a membership. Ids, never emails (any Entra tenant admin can set an email claim). Only in the server env file |
| `OUTREACH_PACE_SECONDS` | Utskick (#144): the least time between two batch drafts in one mailbox (default 1, at most 60). Not a secret |
| `MAIL_PROVIDER_MODE` | `real` (the registered mail providers) or `fake` (an in-memory mailbox with fictional mail for development and tests, #67); `fake` is refused in production |
| `IMAP_ALLOW_PRIVATE_HOSTS` | `true` lets an IMAP mailbox (#126) point at a private or loopback address, such as the local GreenMail server ([imap.md](email/imap.md)); default `false`, refused in production, where every resolved address must be public |
| `IMAP_PINNED_CERT_FILE` | A PEM certificate that IMAP connections trust instead of the public CAs (the local GreenMail server's self-signed certificate); the chain is verified, the host name is not. Unset by default and refused in production |
| `MAIL_OWA_COMPOSE_DEEPLINK` | `true` opens Outlook drafts through the compose deeplink instead of the draft's `webLink` (#75, [owa-links.md](email/owa-links.md)); default `false`, and it stays off until the deeplink has been verified by hand |
| `HEARTBEAT_URLS` | JSON `{job_name: url}` of the external monitor's heartbeat URLs (#105, [monitoring.md](ops/monitoring.md)); unguessable, so keep them in the env file only |
| `RATE_LIMITS` | JSON overrides of the rate limit buckets, e.g. `{"export": {"limit": 20}}`; empty = the defaults ([rate-limits.md](security/rate-limits.md), #109) |
| `LOG_LEVEL`, `LOG_FORMAT` | `INFO`…; `json` everywhere except development (`console`) |

Generate values with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"                               # SESSION_SECRET, passwords
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # Fernet key
```

After rotating because of a suspected leak, also follow the [incident runbook](ops/incident-response.md): check the logs and the audit log for misuse.

## Rules

- Never log env values. `Settings` stores secrets as `SecretStr`, so `repr()` shows `**********`.
- Never paste secrets or real customer data into issues, pull requests, screenshots or
  prompts that end up in commits.
- Real export files (Excel, CSV, contacts, saved emails) go only in the git-ignored
  [`private/`](../private/README.md) folder.
