# Älgamo CRM

Multi-organization CRM, built first for **Älgamo Software AB** (makers of [Attestro](https://algamo.se)). It keeps track of companies, contact persons, outreach status, follow-ups and offert status in one place, and connects to Microsoft 365 / Outlook so you can see at a glance whether someone has replied.

Planned organizations:

- **Älgamo Software AB**: customer outreach for Attestro.
- **Partner organizations**: other teams with many users and their own pipelines. Members change over time, so record history and ownership handover matter.

> **Status:** under development. All work is tracked in [GitHub Issues](../../issues); start with the roadmap issue (#157).

## Hard rules (non-negotiable)

The full rules, and where each one is enforced, are in [docs/hard-rules.md](docs/hard-rules.md). In short:

1. **The CRM never sends email by itself.** It prepares a draft and opens it in Outlook; a human presses *Send*. The app **never requests the Microsoft Graph `Mail.Send` scope**.
2. **No real customer data in this repository.** The repo is public. Seed data is fictional; secrets live only in environment files.
3. **Multi-tenant from day one.** Every business table carries `organization_id`, protected by Postgres row-level security.
4. **History for everything.** Every change is stored as who, when, field and old → new value; deletes are soft and can be restored.
5. **Swedish UI, English code.**
6. **EU only.** Hosting and database live in the EU, in line with GDPR.

## Stack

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

## Local development

Prerequisites: [uv](https://docs.astral.sh/uv/) (installs Python 3.11 from `.python-version`), Node.js (version in `frontend/.nvmrc`) and Docker Desktop or Docker Engine. `docker-compose.yml` is for local development only; it starts Postgres 16 on `127.0.0.1:5437` and Redis 7 on `127.0.0.1:6380` (override with `CRM_POSTGRES_PORT` / `CRM_REDIS_PORT`).

PowerShell (Windows):

```powershell
Copy-Item .env.example .env        # once; dummy values work locally (see docs/secrets.md)
docker compose up -d
uv sync
uv run crm db-migrate              # apply SQL migrations (see docs/database.md)
uv run crm db-seed --reset         # fictional demo orgs and users (see docs/seeding.md)
uv run crm serve --reload          # API on http://127.0.0.1:8020
# in a second terminal (background jobs, see docs/background-jobs.md):
uv run crm worker
# in a third terminal:
npm --prefix frontend ci
npm --prefix frontend run dev      # UI on http://localhost:5173, /api is proxied to the API
```

Sign in at http://localhost:5173 as a seeded user, for example `asa.ohman@demo-programvara.example`, with the dev password from [docs/seeding.md](docs/seeding.md#seeded-users), or set `ENABLE_TEST_LOGIN=true` in `.env` and use the test login with just the email. For your own account instead: `uv run crm user-create --email you@example.com --name "Your Name"` (prompts for a password).

bash (Linux / macOS) is the same:

```bash
cp .env.example .env
docker compose up -d
uv sync
uv run crm db-migrate
uv run crm db-seed --reset
uv run crm serve --reload &
uv run crm worker &
npm --prefix frontend ci
npm --prefix frontend run dev
```

Signing in: the CRM never sends email, so there is no self-signup or password reset by mail. Users are created from the command line (`crm user-create`, add `--microsoft-only` for a user without a password), and `crm user-set-password` / `crm user-deactivate` change or end their access (both sign out every session of that user). Everyone else joins through invitation links (Inställningar → Medlemmar, or the platform admin's Administration → Användare). A locked-out user gets a single-use reset link from the platform admin's user page, from an org admin (members of that organization only) or from `crm user-reset-link --email <address>`; the admin shares it and nothing is emailed. See [docs/runbooks/users.md](docs/runbooks/users.md). With `ENABLE_TEST_LOGIN=true` outside production, the login page also offers a password-free test login for existing users.

Checks:

```bash
uv run ruff check
uv run ruff format --check
uv run pytest                      # unit tests
uv run pytest -m integration -n 4  # against the local Postgres and Redis (see docs/testing.md)
npm --prefix frontend run ci       # typecheck, lint, format check, tests, build
```

## Production

Runs on the shared Hetzner server (EU) as sandboxed systemd services behind the host nginx. Provisioning, deploys (`deploy/deploy.sh`) and rollback: [docs/operations.md](docs/operations.md). Where data lives: [docs/hosting.md](docs/hosting.md).

## Contributing

- [Hard rules](docs/hard-rules.md): read these first.
- [CONTRIBUTING.md](CONTRIBUTING.md): prerequisites, conventions, stack and checks.
- [docs/](docs/README.md): architecture and decision records.
- [SECURITY.md](SECURITY.md): report vulnerabilities privately, never in public issues.

Features and bugs are filed as GitHub Issues using the templates. Each PR closes one issue. Milestones group issues into releases (v0.1 Foundation → v0.2 Kunder → v0.3 E-post → v0.4 Uppföljning).

## License

[Apache License 2.0](LICENSE). Copyright 2026 Älgamo Software AB; see [NOTICE](NOTICE).
