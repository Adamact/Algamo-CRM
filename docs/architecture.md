# Architecture

Älgamo CRM is a single deployment on Adam's existing Hetzner server in the EU, shared with Attestro but isolated from it (own system user, own database and role, own Redis database). One instance serves several organizations, separated by Postgres row-level security.

## Components

```
                       Browser (React app, Swedish UI)
                                    │  HTTPS, one origin: crm.algamo.se
                                    ▼
             ┌──────────────── host nginx ────────────────┐
             │  TLS termination, static React build (/),  │
             │  reverse proxy for /api, X-Request-ID      │
             └──────────────────────┬─────────────────────┘
                                    │ 127.0.0.1
                                    ▼
                    crm-api  (systemd: uvicorn + FastAPI)
                       │                         │
          SQL as crm_app (RLS, no BYPASSRLS)     │ enqueue jobs
                       ▼                         ▼
          PostgreSQL 16 — database "crm"     Redis (own DB number)
                       ▲                         │
                       │                         ▼
                       └──────────── crm-worker  (systemd: arq)
                                                 │
                                                 │ delegated Mail.ReadWrite
                                                 ▼
                                    Microsoft Graph: create drafts,
                                    read sent items and replies.
                                    Never Mail.Send.
```

| Component | What it does |
|---|---|
| **nginx** (host) | TLS, serves the built frontend, proxies `/api` to `crm-api` on `127.0.0.1`. |
| **crm-api** | FastAPI app (`src/crm`). Auth, org-scoped REST API, audit middleware. |
| **crm-worker** | arq worker. Mailbox sync, follow-up timers, imports and exports. |
| **PostgreSQL 16** | Database `crm`. Schema owned by `crm_owner` (used only by `crm db-migrate`); the app connects as `crm_app`. |
| **Redis** | Job queue and rate limits; its own database number, never shared with Attestro. |
| **Microsoft Graph** | Drafts only. The user opens each draft in Outlook and presses Send. |

Deployment files (systemd units, nginx server block, scripts) live in `deploy/` (#12). Local development replaces nginx with the Vite dev server and runs Postgres and Redis in Docker; see [README.md](../README.md#local-development).

## Request flow

1. The browser calls `/api/...` on the same origin with a session cookie.
2. nginx forwards the request with an `X-Request-ID`; the API logs one access line per request without query strings or personal data.
3. The API authenticates the session, resolves the active organization, and opens a transaction that sets `app.org_id`. Every query runs as `crm_app`, so row-level security applies, and also filters by `organization_id`.
4. Mutations write field-level history and an audit log row in the same transaction.
5. Slow or external work (mail sync, imports) is enqueued to Redis and run by `crm-worker` with the same org-scoped transaction helper.

## Where the hard rules are enforced

The rules themselves are in [hard-rules.md](hard-rules.md).

| Rule | Enforcement point |
|---|---|
| **R1** Never send email | OAuth scope builder refuses any scope in `FORBIDDEN_MAIL_SCOPES` (#7); CI guardrail rejects send scopes, send endpoints and mail libraries in the code (#5). The app holds no token that could send. |
| **R3** Tenant isolation | RLS with `FORCE ROW LEVEL SECURITY` on every business table; `crm_app` without `BYPASSRLS` and a startup guard (#4); `set_config('app.org_id', …, true)` per transaction plus explicit `organization_id` filters (#16); cross-org tests and the isolation harness (#20). |
| **R4** History | History trigger writing field-level changes to `record_events` (#18) and audit middleware for every mutating request (#19); soft delete with restore (#21). |
| **R6** EU only | Everything runs on the single EU server; any new data-processing service must be EU-hosted and listed in `docs/hosting.md` (#12). |
