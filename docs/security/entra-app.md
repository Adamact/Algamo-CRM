# Entra app permission audit

The CI guardrail ([R1](../hard-rules.md#r1-never-send-email)) checks the scopes the code requests; it cannot see what is configured in the Azure portal. This page records what **is** configured on each app registration, so a send permission added by hand would be noticed. Setup: [entra-app-registration.md](../entra-app-registration.md).

Re-check at every milestone, and after any change in the portal: **App registrations → (app) → API permissions**, and also **Enterprise applications → (app) → Permissions** for what was consented.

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
| _not yet checked_ | Staging (#104) | | | Operator |

Add a row per check; never delete old rows.
