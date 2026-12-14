# Hard rules

These rules are not negotiable. Each one names where it is enforced. "(#n)" is the issue that adds the enforcement; until it lands, the rule holds by review.

## R1 Never send email

The CRM prepares drafts (recipient, subject, body) and opens them in the user's own mail client. A human presses Send.

- **Never request Microsoft Graph `Mail.Send`**, `Mail.Send.Shared` or the `https://graph.microsoft.com/.default` scope. Never request Gmail send-capable scopes (`gmail.send`, `gmail.compose`, `https://mail.google.com/`).
- Drafts are created with delegated `Mail.ReadWrite` (`POST /me/messages`) and opened via the message `webLink`. Fallbacks: a `.eml` file with `X-Unsent: 1`, or a `mailto:` link.
- Never call `/sendMail` or `/messages/{id}/send`.
- The app sends no system email either. Invites and password resets are copyable links or drafts.
- No SMTP and no mail-sending library (`smtplib`, `aiosmtplib`, `fastapi-mail`, SendGrid, Resend, Postmark, Mailjet, SES, `nodemailer`, …).

**Enforced by:** the `guardrails` CI job ([scripts/guardrails/r1_mail.py](../scripts/guardrails/r1_mail.py)) and `FORBIDDEN_MAIL_SCOPES` in [src/crm/security/forbidden_scopes.py](../src/crm/security/forbidden_scopes.py) (#5); the runtime scope check in the OAuth scope builder (#7).

## R2 No real data in the repo

The repository is public.

- Seeds and fixtures are fictional only: reserved domains (`example.com`, `*.example`, `*.test`, `*.invalid`), fiction phone number ranges, invalid organization and personal identity numbers.
- Real export files (Excel, CSV, vCard, saved mail) live only in the gitignored `private/` folder.
- Secrets live only in the local `.env` and in the env file on the server. Never in code, docs, issues, PRs, screenshots or prompts that end up in commits.

**Enforced by:** `.gitignore` (#3); gitleaks ([.gitleaks.toml](../.gitleaks.toml)) and the R2 data rules in `guardrails` ([scripts/guardrails/r2_data.py](../scripts/guardrails/r2_data.py)) (#5).

## R3 Tenant isolation

- Every business table has `organization_id uuid not null`.
- Postgres row-level security with `FORCE ROW LEVEL SECURITY` on every business table.
- The app connects as a non-superuser role without `BYPASSRLS` (`crm_app`) and refuses to start otherwise.
- The organization is set per transaction with `set_config('app.org_id', …, true)` (the `SET LOCAL` equivalent).
- Queries **also** filter explicitly by `organization_id`.
- Every org-scoped endpoint gets an automated cross-org test.

**Enforced by:** the role guard and global-table allowlist (#4); `crm_enable_org_rls()` and the org-scoped table convention in [architecture/multi-tenancy.md](architecture/multi-tenancy.md) (#15); the tenancy helpers and isolation harness in the multi-tenant epic (#15, #16, #20).

## R4 History for everything

- Every mutation writes field-level change history: actor, organization, entity type and id, action, field, old → new value, timestamp.
- Every mutating request writes the append-only audit log.
- Deletes are soft (`deleted_at`, `deleted_by`) and can be restored from Papperskorg. Hard delete only through the audited GDPR erasure flow.

**Enforced by:** the history trigger `crm_track_changes`, the hard-delete block and append-only `record_events` ([architecture/history-and-audit.md](architecture/history-and-audit.md), #18); the audit middleware (#19) and soft delete with Papperskorg (#21).

## R5 Swedish UI, English code

- Code, identifiers, comments, commits, issues and PRs are in English.
- All UI copy is Swedish and comes from the i18n catalog; no string literals in components. English UI is added later.
- The API returns error **codes**, never Swedish sentences.

**Enforced by:** the i18n catalog and `check-i18n` script (#6).

## R6 EU only

Hosting is an existing Hetzner server in the EU. Any new service that stores or processes CRM data needs an EU location and a row in `docs/hosting.md`.

**Accepted exception:** the Claude connector (#391). What Claude reads and changes through it is processed by Anthropic (US). The owner accepted this on 2026-12-14 ([ADR 0005](adr/0005-claude-connector.md), amended the same day for write tools); the connector is off until an admin switches it on for the organization, and it can change records only where an admin has also allowed changes and the member has allowed them when connecting.

**Enforced by:** review; `docs/hosting.md` (#12).

## R7 Offert is a deal stage

"Offert skickad" is a deal stage. Since #119 a quote (Offert) is also its own record on a deal (`quotes`), but the stage stays: a sent quote moves its deal forward to the stage through `sync_deal_stage_from_quote` (`crm.kunder.quotes`), never backwards and never to won or lost. Every path that marks a quote sent (the status actions in #121, the public API, imports) goes through that service.

**Enforced by:** review.

## R8 Follow-ups prepare, humans send

The follow-up queue prepares drafts. Never auto-send and never schedule a send.

**Enforced by:** R1 enforcement (no send scope exists to use); review.

## R9 One contact at a time

Outreach in v0.x is one contact at a time. Batch drafts and newsletters are Later.

**Enforced by:** review.
