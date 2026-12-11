# Entra app permission audit

The CI guardrail ([R1](../hard-rules.md#r1-never-send-email)) checks the scopes the code requests; it cannot see what is configured in the Azure portal. This page records what **is** configured on each app registration, so a send permission added by hand would be noticed. Setup: [entra-app-registration.md](../entra-app-registration.md).

Re-check at every milestone, and after any change in the portal: **App registrations → (app) → API permissions**, and also **Enterprise applications → (app) → Permissions** for what was consented.

## Registrations

Each instance has its own app registration, client id and client secret; staging never uses production's (checked by `deploy/check_env_distinct.sh`, [environments.md](../ops/environments.md#secrets)). Both have the same settings as in [entra-app-registration.md](../entra-app-registration.md) (Web platform, `AzureADandPersonalMicrosoftAccount`, no wildcards) and exactly the same delegated permissions below.

| Registration | Name in Entra | Redirect URIs | Client secret |
|:--|:--|:--|:--|
| Production | Älgamo CRM | `https://crm.algamo.se/api/auth/microsoft/callback`, `https://crm.algamo.se/api/mail/microsoft/callback`, `https://crm.algamo.se/api/mail/microsoft/admin-consent/callback`, and the `http://localhost:5173/…` dev URIs | `/etc/crm/crm.env` |
| Staging (#104) | Älgamo CRM (staging) | `https://crm-staging.algamo.se/api/auth/microsoft/callback`, `https://crm-staging.algamo.se/api/mail/microsoft/callback`, `https://crm-staging.algamo.se/api/mail/microsoft/admin-consent/callback`; nothing else | `/etc/crm-staging/crm-staging.env` |

On staging only [test mailboxes](../ops/environments.md#test-mailboxes) sign in and connect. **Never `Mail.Send`** on either registration.

## Expected delegated permissions

| Permission | Why | Since |
|:--|:--|:--|
| `openid`, `profile`, `email` | Sign in | #7 |
| `User.Read` | Sign in (lets strict tenants use user consent) | #7 |
| `offline_access` | Refresh tokens for mailbox sync | MAIL epic |
| `Mail.ReadWrite` | Create drafts and read mail; does **not** include sending | MAIL epic |
| `Mail.Read` | Only if the MAIL epic needs it | MAIL epic |

**Never present:** `Mail.Send`, `Mail.Send.Shared`, any **application** (app-only) mail permission, or anything granted through `.default`.

## Audit log

| Date | Registration | Configured permissions | `Mail.Send` / `Mail.Send.Shared` / app-only mail absent | Checked by |
|:--|:--|:--|:--|:--|
| _not yet checked_ | Production (`crm.algamo.se`) | | | Operator |
| _not yet checked_ | Staging, "Älgamo CRM (staging)" (`crm-staging.algamo.se`, #104) | | | Operator |

Add a row per check; never delete old rows.
