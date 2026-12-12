# Threat model

The security baseline of Älgamo CRM. STRIDE-style, kept short and current: update it when a change adds an asset, an actor, a trust boundary or a mitigation (the PR template asks). Reviewed at every milestone.

The repository is public, so nothing here relies on the code being secret.

## Assets

| Asset | Where | Why it matters |
|:--|:--|:--|
| Contact PII (names, emails, phones, notes) | Postgres, per organization | Several organizations' customers and sponsors; GDPR |
| Synced email bodies and metadata | Postgres (MAIL epic) | Private correspondence |
| Synced meeting metadata | Postgres, per organization (#127): time, participants, optional subject; never bodies (`Calendars.ReadBasic`) | Who meets whom |
| Mailbox OAuth refresh tokens | Postgres, Fernet-encrypted (#108) | **Highest value**: access to users' mailboxes |
| Password hashes (argon2) and session token hashes | Postgres (`users`, `user_sessions`) | Account takeover |
| Integrity of field history and audit log | `record_events`, `audit_log` (append-only) | R4; evidence after an incident |
| Memberships and roles | Postgres | Who may see which organization |
| Encrypted backups | Hetzner Storage Box (age, #13) | A full copy of everything |
| Imported spreadsheets | Import staging (IMP epic) | Bulk PII |
| Quote PDFs | `CRM_FILES_DIR` on the server, each file encrypted with its own key, the key Fernet-encrypted in `attachments` (#122) | Offers with prices and named contacts |
| The shared server | Hetzner, EU | Hosts this app and one other production app |

## Actors

- Anonymous internet.
- An authenticated user of **another** organization.
- A malicious or careless member of the **same** organization, including a member who has left a partner organization.
- A compromised member account (password or Microsoft).
- A compromised PyPI or npm package, or GitHub Action.
- A compromise of the other app on the same server.
- Takeover of one of the operator's accounts: GitHub, Hetzner console, server SSH, Entra admin, DNS registrar, Storage Box.

## Trust boundaries

| Boundary | Control |
|:--|:--|
| Browser ↔ host nginx | TLS, security headers, HSTS (#12, #103) |
| nginx ↔ uvicorn | `127.0.0.1` only; `X-Forwarded-For` trusted from localhost only |
| API / worker ↔ Postgres | CRM roles only (`crm_app` without BYPASSRLS, `crm_owner` for migrations); pg_hba limits them to the `crm` database |
| API / worker ↔ Redis | CRM ACL user limited to `crm:*` keys, or its own DB number |
| API / worker ↔ Microsoft Entra / Graph | OAuth with PKCE and signed single-use state; least-privilege delegated scopes (R1) |
| A website's server ↔ `POST /api/inbound/forms/{id}` | HMAC-SHA256 over timestamp and raw body with a per-endpoint secret (encrypted at rest, shown once), 5-minute window, 16 KB body, rate limits per IP prefix and per endpoint; the handler sees only the endpoint's organization before RLS applies (#123) |
| The CRM → an organization's webhook URL | HTTPS on port 443 only; every resolved address must be public, checked on save and at each delivery, and the request goes to the checked address (TLS name and Host header kept), so DNS rebinding cannot reach the internal network; no redirects, 10 s timeout; HMAC-SHA256 signature with a per-endpoint secret (encrypted at rest, shown once) (#137) |
| CRM processes ↔ the co-hosted app | Own OS user, database and roles, Redis user, secrets, systemd sandbox and limits (#12, #106) |
| Server ↔ Storage Box | SFTP on port 23 with a dedicated key and pinned host key; dumps encrypted before they leave (#13) |
| GitHub Actions ↔ repository | No production secrets in CI in v0.x |
| Operator laptop ↔ server | SSH with keys (operator hardening checklist) |

## Threats and mitigations

| Threat | Mitigation | Where |
|:--|:--|:--|
| Cross-organization leak through a missing `organization_id` filter (R3) | Explicit filters plus FORCE RLS with a transaction-local org context; runtime role without BYPASSRLS; isolation suite for every table and endpoint | #15, #16, #4, #106, #20 |
| Quote PDFs read from a copied disk or backup, from another organization, or kept after an erasure (#122) | Each file encrypted with a key of its own, stored Fernet-encrypted in its row (rotated by `crm secrets-reencrypt`); files outside the web root, never served by nginx, only through the API after the org and permission checks (FORCE RLS, isolation suite); storage keys checked against a strict pattern before touching the disk; `%PDF-` and 10 MB checked while reading (nginx allows 11 MB on that route only); downloads `Content-Disposition: attachment`, `no-store`, nosniff; a GDPR erasure deletes the subject's quote PDFs (the row and so the key at once, the file by the daily sweep); backups age-encrypted and pruned after 30 days | #122, [drafts.md](../email/drafts.md#attachments) |
| Bulk drafts used to reach people who said no, or to burn the domain's reputation (#144) | Drafts only, one recipient each, the member sends every one by hand (R1); the skip rules ("Kontakta inte", "Ej intresserad", suppressed, deleted, an open draft) run at the preview, at the start and before each draft; at most `batch_max_size` recipients per batch and `batch_daily_draft_cap` drafts per member and day; at most one draft per second per mailbox, one batch per mailbox at a time; Graph's `Retry-After` honoured; only the batch's creator may start it; every step audited | [drafts.md](../email/drafts.md#utskick-many-drafts-at-once-144) |
| SQL injection | Parameterized psycopg queries only, `psycopg.sql` for identifiers, never string-formatted SQL; ruff `S608`; review | CONTRIBUTING |
| Mailbox tokens stolen from a DB dump or backup | Fernet keyring with rotatable keys; backups encrypted with age; rotation runbook | #108, #13, #110, [secrets.md](../secrets.md) |
| The CRM sending email by itself (R1) | No `Mail.Send`, `Mail.Send.Shared` or `.default` ever requested; CI guardrail and runtime scope guard; Entra portal audit | #5, #7, #68, [entra-app.md](entra-app.md) |
| Stored XSS from synced HTML email bodies | Sanitized, sandboxed rendering; strict CSP | MAIL epic, #103 |
| CSV injection in exports (`=`, `+`, `-`, `@`) | Escaping on export | IMP epic |
| Malicious import files (zip bombs, huge files) | Size and row limits | IMP epic |
| CRLF / header injection in `mailto:` links and draft subjects; open redirect via "open draft" links | Encoding and allow-listed targets | MAIL epic |
| CSRF | Origin check on unsafe methods (#8); full CSRF hardening; a GET that starts an OAuth flow which ends by changing state ("Anslut Outlook") requires `Sec-Fetch-Site: same-origin` (or a same-origin Referer) | #8, #103, security review 2026-12-12 |
| Password guessing and credential stuffing | argon2, login throttling per email and IP | #8, #107 |
| A reset link used after its purpose (a second link, or a member who joined another organization after an org admin made it) | A reset or password change voids every open link of the user; gaining an active membership voids them too (trigger on `memberships`) | #25, security review 2026-12-12 |
| A departed member keeps access; stolen session | Membership checked on every request; absolute and idle session timeouts; revocation | #16, #8, #107 |
| Abuse of expensive endpoints (export, import, draft creation) | Rate limits | #109 |
| A leaked or forgotten public API key | Keys stored as SHA-256 only and shown once; "Endast läsa" unless an admin chose "Läsa och skriva"; org-scoped and under RLS like a member; writes only through the domain services, soft delete only (no erasure), every write in history as "API: {name}" and in the audit log with the key; revocable and expiring; per-key rate limits and a per-IP limit before the key lookup; `last_used_at` and a review banner for keys whose creator left or may no longer manage keys; gitleaks rule and log scrubbing for the key format | #135, #136, [public-api.md](../public-api.md) |
| Secrets or real customer files committed to the public repo | gitleaks and the real-data guardrail in CI; push protection and secret scanning | #5, #102 |
| Supply chain | Dependabot, `pip-audit`, `npm audit`, lockfiles, SHA-pinned Actions, CodeQL | #5, #102 |
| PII or secrets in logs (OAuth `code`/`state`, invite and reset tokens, search terms) | nginx access log without query strings and with path tokens replaced by `-`; app log keeps route templates only | #12, #103, #3, #105 |
| A CRM compromise spreading to the co-hosted app, or starving it of memory, CPU or connections | Separate OS user, roles, database, Redis user; systemd sandbox and resource limits | #12, #106 |
| Data loss or ransomware | Nightly encrypted off-site backups, restore drills, hardened retention | #13, #110 |
| Code run as root, `postgres` or `crm-backup` changed by the `crm` user (the backup unit, the restore drill) | The backup and restore scripts, their Python modules and their own Python with hash-pinned psycopg wheels are installed root-owned in `/usr/local/lib/crm-tools` from root's clone; the restore refuses to run from anywhere else and runs Python isolated (`-I`); the app's migrations are read as data only | security review 2026-12-12, [operations.md](../operations.md) |
| An org admin reading a member's mail by resetting their password | No org-made reset link for a member whose mailbox is connected in the organization or whose synced mail is there; the platform admin makes it | security review 2026-12-12, [users.md](../runbooks/users.md) |
| Staging's test login reached from the server without basic auth (`127.0.0.1:8101`) | nginx adds a secret gate header behind basic auth; staging's test login refuses requests without it | security review 2026-12-12, [environments.md](../ops/environments.md#access-control-basic-auth) |
| A forged From (the member's own address) making received mail look sent by the member, or marking a draft as sent | The owner's address counts as outbound only outside the inbox and junk folders; Sent Items always outbound | security review 2026-12-12, [mail-accounts.md](../email/mail-accounts.md) |
| Tampering with the audit log or history | Append-only tables and triggers; no UPDATE/DELETE for `crm_app`; audited redaction only | #18, #19, #106 |
| Operator account takeover | MFA with passkeys or security keys, key-only SSH, fine-grained tokens | [operator-hardening.md](../ops/operator-hardening.md) |
| A whole organization deleted by mistake or by an attacker (#118) | Operator-only CLI, no route; an export within 30 days or a recorded waiver; 30 read-only days with cancel; the purge functions refuse any organization that is not offboarding past its date; zero-rows verification before the organization row goes; backups still hold it for 37 days | #118, [runbook](../runbooks/offboard-organization.md) |
| An offboarded organization reappearing after a restore | The `org_purge` journal line; the replay after any restore deletes it again | #118, #116 |
| An erased person reappearing after a restore, sync or import | Suppression list and re-applying the erasure log | #116, #112, [operations.md](../operations.md) |
| Personal data left behind by an erasure in a table that links to a contact | The personal-data registry; a test fails for any table with a contact-like column **or any foreign key to `people`** that is not registered; cached public API responses that show an erased record are deleted | #115, #116, #136 |
| A public website form undoing a member's deletion, or keeping an erased person's data | Only live records match; a contact or organisationsnummer in the Papperskorg holds the submission for a member to restore and retry; a submission for an erased address keeps no payload | security review 2026-12-12, [inbound-forms.md](../integrations/inbound-forms.md) |
| Forged or flooded website form submissions creating junk leads | Signed requests only, uniform 401/404 answers, idempotent `submission_id`, 24-hour duplicate check, per-endpoint limit; nginx per-IP limit and a 16 KB body cap; erased addresses are refused; nothing is ever e-mailed back, so the endpoint cannot be used to send mail | #123, [inbound-forms.md](../integrations/inbound-forms.md) |
| A webhook URL used to reach internal services (SSRF), or to carry personal data out unnoticed | Public-address checks at save and at every delivery, connection pinned to the checked address, no redirects, no proxy or connection reuse; a receiver gets 15 s per request and only its answer's first bytes are read, and organizations are dispatched in random order with a time budget each, so a hostile receiver cannot stall the worker or other organizations (security review 2026-12-12); only admins create webhooks, each with a recorded GDPR confirmation; payloads hold API-visible record fields only (no mail content, tokens or secrets), are cleared after 30 days and on erasure; every change is audited | #137, [webhooks.md](../integrations/webhooks.md) |
| The platform operator reading or changing an organization's data | No membership and no bypass: only an owner's support grant opens an organization, limited to 24 hours, re-checked per request, revocable, with the support actor in history and audit and no access to mailboxes (no mailbox search, no drafts), no list export or import; every read audited; a grant ends when its owner loses owner rights | #17, #33, security review 2026-12-12, [support-access.md](support-access.md) |
| Real mailbox data ending up in staging | Staging gets fictional data only and no production mailbox credentials | #104 |

## Accepted risks

| Risk | Why accepted | Owner | Review |
|:--|:--|:--|:--|
| A single operator with production access | Small deployment; the operator's accounts are hardened and a break-glass note exists | Älgamo Software AB (operator) | 2027-06-01 |
| No in-app MFA for password accounts in v0.x | Members are encouraged to use "Logga in med Microsoft", where their Microsoft MFA applies; TOTP is a Later candidate | Älgamo Software AB (operator) | 2027-06-01 |
| The server is shared with another app: a kernel or root compromise affects both | Separate users, roles, databases and sandboxing limit everything below root | Älgamo Software AB (operator) | 2027-06-01 |

## Recorded decisions

- **No Gmail provider for now.** Gmail offers no draft-only scope: `gmail.compose` also allows sending, so a Gmail provider would break R1's permission rule. It is not built until a send-incapable approach exists, and that needs a new decision by the owner first.
