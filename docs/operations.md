# Operations

How Älgamo CRM runs on the shared Hetzner server: provisioning, deploys and rollback, logs, isolation checks, and dates to keep track of. Components are in [architecture.md](architecture.md), where data lives in [hosting.md](hosting.md), secrets and rotation in [secrets.md](secrets.md). Every file referenced here is in `deploy/`.

## Overview

| | Production | Staging (optional) |
|:--|:--|:--|
| Instance / system user | `crm` | `crm-staging` |
| Host | `crm.algamo.se` | `crm-staging.algamo.se` |
| Checkout | `/var/www/crm/app` | `/var/www/crm-staging/app` |
| Env file | `/etc/crm/crm.env` (0640 root:crm) | `/etc/crm-staging/crm-staging.env` |
| State | `/var/lib/crm` (`deployed.json`) | `/var/lib/crm-staging` |
| Units | `crm-api`, `crm-worker` | `crm-staging-api`, `crm-staging-worker` |
| API port (127.0.0.1 only) | 8100 | 8101 |
| Database | `crm` in the existing cluster | `crm_staging` in its **own** cluster (see Staging) |
| Limits | API 768M / 100 % CPU, worker 512M / 50 % | API 384M, worker 256M |

nginx serves `frontend/dist` and proxies `/api/` to uvicorn on `127.0.0.1:<port>`. uvicorn, Postgres and Redis listen on localhost only; no new public ports. Attestro's users, units and nginx server blocks are never touched.

## Provisioning (once per instance)

Run on the server as root. The session that wrote these files never needed SSH; every step below is manual and idempotent.

1. **Prerequisites.** Ubuntu 22.04 with the existing nginx, Postgres 16 and Redis; `git`, `gettext-base` (`envsubst`), `curl`, Node.js (the version in `frontend/.nvmrc`) and [uv](https://docs.astral.sh/uv/) installed system-wide (`/usr/local/bin/uv`). Check that the ports are free: `ss -ltnp | grep -E ':810[01]'` prints nothing.
2. **DNS.** An A (and AAAA) record `crm.algamo.se` → the server. If `algamo.se` has a CAA record it must allow `letsencrypt.org`.
3. **Provision.** Clone the repo anywhere (e.g. `/root/algamo-crm`) and run:
   ```bash
   sudo deploy/provision.sh crm
   ```
   It creates the `crm` system user (`/usr/sbin/nologin`), `/var/www/crm/app` (a clone), `/var/lib/crm`, `/etc/crm/crm.env` (a skeleton with `replace-me` values, never overwritten), the two systemd units (enabled, not started), the sudoers rule for deploys, and the nginx server block, HTTP-only until the certificate exists.
4. **TLS.**
   ```bash
   sudo certbot certonly --webroot -w /var/www/letsencrypt -d crm.algamo.se
   sudo deploy/provision.sh crm      # again: now installs the HTTPS server block
   ```
   Renewal is the existing certbot timer. Add `--deploy-hook "systemctl reload nginx"` to the renewal config if it is not there yet.
5. **Database.** Create the roles and database (prompts for the two passwords; scram-sha-256):
   ```bash
   sudo -u postgres psql -v db=crm -f deploy/postgres/create_db.sql
   ```
   Then add the lines from `deploy/postgres/pg_hba.snippet` to `pg_hba.conf`, directly below `local all postgres peer`, and `sudo systemctl reload postgresql`. The CRM roles can now reach only the `crm` database, only over localhost; no other role can connect to `crm`.
6. **Redis.** Prefer the ACL user from `deploy/redis/acl.snippet` (keys `crm:*` only). Without ACLs, pick a DB number Attestro does not use (`redis-cli INFO keyspace`).
7. **Secrets.** Fill in every `replace-me` in `/etc/crm/crm.env`: both database URLs (`crm_app` for `DATABASE_URL`, `crm_owner` for `MIGRATION_DATABASE_URL`), `REDIS_URL`, `SESSION_SECRET` (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`), Microsoft settings once [Sign in with Microsoft](entra-app-registration.md) is registered. `ENABLE_TEST_LOGIN` stays unset in production.
8. **First deploy.**
   ```bash
   sudo -u crm /var/www/crm/app/deploy/deploy.sh crm
   ```
9. **First admin.**
   ```bash
   sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm user-create --email <you> --name "<Your Name>"
   ```
   (prompts for the password; `crm-cli.sh` runs any `crm` command with the instance's env file).
10. **Check** (see "Verifying isolation" below) and note the results in #12.

## Deploying

```bash
sudo -u crm /var/www/crm/app/deploy/deploy.sh crm
```

1. Refuses if the checkout has local changes; fast-forwards `main` to `origin/main`.
2. `uv sync --frozen --no-dev`; builds the frontend into `frontend/dist.new` (with `nice`). nginx keeps serving the old `dist` meanwhile.
3. `crm db-migrate --check`, then `crm db-migrate`. **A failing migration stops the deploy before any restart**: the checkout and virtualenv are restored to the previous commit and the old processes keep serving. Fix forward with a new commit.
4. Swaps `dist.new` → `dist`, restarts `crm-api` and `crm-worker` (allowed by `/etc/sudoers.d/crm-deploy`, which permits exactly that), and polls `https://crm.algamo.se/api/health` for up to 60 s.
5. Writes the commit, the previous commit and the time to `/var/lib/crm/deployed.json`.

The frontend is built on the server. `npm ci && npm run build` peaks at a few hundred MB; if the server runs short of memory during deploys, build in CI and copy `frontend/dist` instead (a follow-up).

Migrations are backward compatible (expand/contract, [database.md](database.md)): the old code keeps working while a migration runs, and after a rollback.

### Rolling back

```bash
cat /var/lib/crm/deployed.json                                   # "previous": "<sha>"
sudo -u crm /var/www/crm/app/deploy/deploy.sh crm --rollback <sha>
```

Checks out `<sha>` (detached), rebuilds and restarts **without running migrations**. The next normal deploy returns to `main`.

## Logs

- API and worker: `journalctl -u crm-api -u crm-worker --since today` (JSON lines, ids only, never names or emails: [logging.md](logging.md)). Find a request by its id: `journalctl -u crm-api | grep <request_id>`.
- nginx: `/var/log/nginx/crm.access.log` (no query strings, so no OAuth codes or search terms) and `crm.error.log`.
- Retention: journald is host-wide. `deploy/systemd/journald-crm.conf` keeps about 30 days (`MaxRetentionSec=30day`), but it also applies to Attestro's logs, so `provision.sh` does not install it. Decide, then `sudo cp deploy/systemd/journald-crm.conf /etc/systemd/journald.conf.d/crm.conf && sudo systemctl restart systemd-journald`.

## Verifying isolation

| Check | Command | Expected |
|:--|:--|:--|
| Sandbox | `systemd-analyze security crm-api` | exposure "OK" or better (note the score) |
| Limits | `systemctl show crm-api -p MemoryMax,CPUQuotaPerSecUSec,TasksMax` | 768M, 1s, 256 |
| User and binding | `ps -o user= -C uvicorn`; `ss -ltnp \| grep 8100` | `crm`; `127.0.0.1:8100` only |
| No superuser / BYPASSRLS | `sudo -u postgres psql -c "select rolname, rolsuper, rolbypassrls from pg_roles where rolname like 'crm%'"` | both `f` (the API also refuses to start otherwise) |
| Database separation | `crm_app` → Attestro's database; Attestro's role → `crm` | both rejected |
| Redis | as the crm ACL user: `SET other:key 1` | `NOPERM`; `SCAN 0` shows only `crm:*` |
| Headers | `curl -sI https://crm.algamo.se` | HSTS (no includeSubDomains), nosniff, Referrer-Policy, X-Frame-Options, CSP, X-Robots-Tag |
| Test login off | `curl -si -X POST https://crm.algamo.se/api/test/login` | 404 |
| Seed refused | `sudo -u crm deploy/crm-cli.sh crm db-seed` | exits non-zero (production) |
| Attestro | its site and API | respond exactly as before |

`MemoryDenyWriteExecute=yes` would raise the sandbox score but can break cffi-based extensions (argon2): try it with `systemctl edit crm-api`, and keep it only if login still works.

## Staging

Optional; fictional data only, **never restored from a production backup** (R2).

The migrations grant privileges to the role `crm_app` by name, and roles are cluster-wide, so staging cannot get its own roles in the production cluster. Give it its own cluster instead:

```bash
sudo pg_createcluster 16 crm_staging --port 5433 --start
sudo -u postgres psql -p 5433 -v db=crm_staging -f deploy/postgres/create_db.sql
sudo deploy/provision.sh crm-staging
```

Then point both database URLs in `/etc/crm-staging/crm-staging.env` at port 5433, give it its own `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEYS`, Redis ACL user or DB number, and `SEED_USER_PASSWORD`; set `ENABLE_TEST_LOGIN=true`; deploy; and seed:

```bash
sudo -u crm-staging /var/www/crm-staging/app/deploy/crm-cli.sh crm-staging db-seed --reset --size medium
```

The app shows the "Testmiljö – endast påhittad data" banner on staging. No production mailbox credentials on staging; whether it may connect a sandbox mailbox is decided in the mail epic.

## Expiring credentials

| Credential | Where the value lives | Expires | Renew |
|:--|:--|:--|:--|
| Microsoft client secret (`MICROSOFT_CLIENT_SECRET`) | `/etc/crm/crm.env`, local `.env` | _fill in when created (max 24 months)_ | see below |
| TLS certificate (`crm.algamo.se`) | `/etc/letsencrypt/live/crm.algamo.se/` | every 90 days | automatic (certbot timer) |

### Microsoft client secret

The Entra app registration's client secret (see [entra-app-registration.md](entra-app-registration.md#client-secret)) lives at most 24 months. When it expires, Sign in with Microsoft stops working (the token exchange fails and users see the generic error); password login is unaffected.

1. At least two weeks before expiry: **Certificates & secrets → New client secret** in the app registration.
2. Put the new value in `/etc/crm/crm.env` (and your local `.env`), restart the API.
3. Sign in with Microsoft once to check, then delete the old secret in the portal.
4. Update the expiry date in the table above.
