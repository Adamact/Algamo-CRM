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

### What each secret is

| Setting | Secret? | Notes |
|:--|:--|:--|
| `DATABASE_URL` | yes (password) | Runtime role `crm_app`: no superuser, no `BYPASSRLS`. |
| `MIGRATION_DATABASE_URL` | yes (password) | Schema owner `crm_owner`; used only by `crm db-migrate`. The API and worker do not need it. |
| `REDIS_URL` | yes if it has a password | Own DB number or ACL user, never shared with other apps on the server. |
| `SESSION_SECRET` | yes | At least 32 bytes. HMAC signing (for example OAuth state). |
| `MICROSOFT_CLIENT_SECRET` | yes | Entra app registration client secret. |
| `TOKEN_ENCRYPTION_KEYS` | yes | Comma-separated Fernet keys, newest first. Encrypt OAuth tokens at rest. |
| `PLATFORM_ADMIN_USER_IDS` | no, but security-relevant | Comma-separated `users.id` UUIDs of the platform admins (may create organizations, no data access without a membership). Ids only, never emails: any Entra tenant admin can set an email claim. Set only in the server env file, after the admin's user exists. |
| `MICROSOFT_CLIENT_ID`, `APP_BASE_URL`, `APP_ENV`, … | no | Still kept out of code so environments differ only by env file. |

Generate values with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"                               # SESSION_SECRET
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # Fernet key
```

## Rotation

| Secret | When | How |
|:--|:--|:--|
| Entra client secret | Before it expires (max 24 months; keep a calendar reminder 1 month ahead) | Create a new secret in Entra, put it in `/etc/crm/crm.env`, restart `crm-api` and `crm-worker`, then delete the old secret in Entra. |
| `SESSION_SECRET` | On suspicion of leak, or yearly | Replace and restart. Only in-flight OAuth sign-ins (state values) become invalid; users retry. |
| Database role passwords | On suspicion of leak, or yearly | `ALTER ROLE crm_app PASSWORD '…'` (and `crm_owner`), update the env file, restart. |
| `TOKEN_ENCRYPTION_KEYS` | On suspicion of leak, or yearly | 1. Put a new key **first** in the list and restart (new tokens use it; old ones still decrypt). 2. Re-encrypt stored tokens in the background (command added by the mail epic). 3. Remove the old key from the list and restart. |

After rotating because of a suspected leak, also check the logs and audit log for misuse.

## Rules

- Never log env values. `Settings` stores secrets as `SecretStr`, so `repr()` shows `**********`.
- Never paste secrets or real customer data into issues, pull requests, screenshots or
  prompts that end up in commits.
- Real export files (Excel, CSV, contacts, saved emails) go only in the git-ignored
  [`private/`](../private/README.md) folder.
