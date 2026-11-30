---
description: Start the local development stack (Postgres, Redis, API, frontend)
---

Start all development services for Älgamo CRM. Run these steps from the main checkout (or your worktree, holding the `app` lock: `bash scripts/lock.sh wait app "<why>"`):

1. If there is no `.env`, copy `.env.example` to `.env` (dummy values work locally, see `docs/secrets.md`).
2. Start the containers: `docker compose up -d`, and check both run (`docker compose ps`): Postgres 16 on `127.0.0.1:5437` and Redis 7 on `127.0.0.1:6380` (unless `CRM_POSTGRES_PORT` / `CRM_REDIS_PORT` override them).
3. `uv sync`, then apply pending migrations: `uv run crm db-migrate` (`uv run crm db-status` lists them).
4. Before starting the API, check port 8020 is free (`netstat -ano | grep :8020`). If something listens there, report what it is instead of killing it: it may be another terminal's app.
5. Start the API in the background: `uv run crm serve --reload` (http://127.0.0.1:8020).
6. Start the frontend in the background: `npm --prefix frontend ci` if `frontend/node_modules` is missing, then `npm --prefix frontend run dev` (http://localhost:5173, proxies `/api` to the API).
7. Check every service answers and report each one's status and port.

If a port is already in use, report which service is already running rather than failing.
