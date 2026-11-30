# Älgamo CRM

Multi-organization CRM, built first for **Älgamo Software AB** (makers of [Attestro](https://algamo.se)). It keeps track of companies, contact persons, outreach status, follow-ups and offert status in one place, and connects to Microsoft 365 / Outlook so you can see at a glance whether someone has replied.

Planned organizations:

- **Älgamo Software AB**: customer outreach for Attestro.
- **Partner organizations**: other teams with many users and their own pipelines. Members change over time, so record history and ownership handover matter.

> **Status:** planning. All work is tracked in [GitHub Issues](../../issues). Start with the roadmap issue.

## Hard rules (non-negotiable)

1. **The CRM never sends email by itself.** It prepares a draft (recipient, subject, body) and opens it in Outlook. A human always presses *Send*. This is enforced at the permission level: the app **never requests the Microsoft Graph `Mail.Send` scope**.
2. **No real customer data in this repository.** The repo is public. Seed data is fictional, and secrets live only in environment variables.
3. **Multi-tenant from day one.** Every business table carries `organization_id`, and every query is scoped by it. Älgamo is the first organization; more may follow.
4. **History for everything.** Every change to every record is stored as who, when, field, and old → new value. It is shown in the record timeline and in an append-only audit log. Deletes are soft and can be restored.
5. **Swedish UI, English code.** UI copy is in Swedish (Kunder, Kontaktpersoner, Uppföljning…). Code, issues and commits are in English.
6. **EU only.** Hosting and database live in EU regions, in line with GDPR.

## Planned stack

| Layer | Choice |
|---|---|
| Backend | Python 3.11, FastAPI, psycopg3 (plain SQL, numbered SQL migrations) |
| Database | PostgreSQL 16 with row-level security per organization (own `crm` database and non-superuser role) |
| Background jobs | arq + Redis worker (mailbox sync, follow-up timers) |
| Auth | Own sessions (argon2, invites, roles) + "Sign in with Microsoft". OAuth tokens encrypted at rest |
| Email | Provider interface. Microsoft Graph first (delegated `Mail.ReadWrite`, **never** `Mail.Send`), Gmail later |
| Frontend | React 18, TypeScript, Vite, TanStack Query, React Router, Recharts |
| Hosting | Existing Hetzner server (EU): sandboxed systemd services behind nginx, served at `crm.algamo.se` |
| Tooling | ruff, pytest, vitest, GitHub Actions CI |

## Workflow

- Features and bugs are filed as GitHub Issues using the templates.
- Each issue has acceptance criteria, and a PR closes its issue (`Closes #123`).
- Milestones group issues into releases (v0.1 Foundation → v0.2 Kunder → v0.3 E-post → v0.4 Uppföljning).
