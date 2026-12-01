# Operations

How Älgamo CRM runs on the shared Hetzner server: provisioning, deploys and rollback, logs, isolation checks, backups and restore, and dates to keep track of. Components are in [architecture.md](architecture.md), where data lives in [hosting.md](hosting.md), secrets and rotation in [secrets.md](secrets.md). Every file referenced here is in `deploy/`.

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

1. Refuses if the checkout has local changes; fast-forwards `main` to `origin/main`. Then asks GitHub for the commit's check runs (`scripts/check_ci.py`) and **refuses a commit whose CI is not green**: a failed, cancelled or still running check, or none at all. The checkout goes back to the previous commit and nothing else has changed. If GitHub cannot be reached and the commit is known to be good, `deploy.sh crm --skip-ci-check` deploys without asking (it logs a warning). A rollback is never asked about.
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

- API and worker: `journalctl --namespace=crm -u crm-api -u crm-worker --since today` (JSON lines, ids only, never names or emails: [logging.md](logging.md)). Find a request by its id: `journalctl --namespace=crm -u crm-api | grep <request_id>`.
- nginx: `/var/log/crm-nginx/crm.access.log` (no query strings, so no OAuth codes or search terms) and `crm.error.log`.
- Retention: the CRM units log to their own journal namespace (`LogNamespace=crm`, #106), configured by `/etc/systemd/journald@crm.conf` (installed by `provision.sh`): 30 days, at most 1 GB, independent of the host journal and the co-hosted app. Always pass `--namespace=crm` to `journalctl`.

## Verifying isolation

| Check | Command | Expected |
|:--|:--|:--|
| Sandbox | `systemd-analyze security crm-api` | exposure "OK" or better (note the score) |
| Limits | `systemctl show crm-api -p MemoryMax,CPUQuotaPerSecUSec,TasksMax` | 768M, 1s, 256 |
| User and binding | `ps -o user= -C uvicorn`; `ss -ltnp \| grep 8100` | `crm`; `127.0.0.1:8100` only |
| No superuser / BYPASSRLS | `sudo -u postgres psql -c "select rolname, rolsuper, rolbypassrls from pg_roles where rolname like 'crm%'"` | both `f` (the API also refuses to start otherwise) |
| Database separation | `crm_app` → Attestro's database; Attestro's role → `crm` | both rejected |
| Redis | as the crm ACL user: `SET other:key 1` | `NOPERM`; `SCAN 0` shows only `crm:*` |
| Headers | `curl -sI https://crm.algamo.se` | HSTS (`max-age=63072000; includeSubDomains`, no preload), nosniff, Referrer-Policy, X-Frame-Options, CSP, X-Robots-Tag |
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

## Backup och återställning

Every night the `crm` database is dumped, encrypted and copied off the server to a Hetzner Storage Box in the EU. The server can write backups but cannot read them: they are encrypted with [age](https://age-encryption.org/) to a public key whose private key Adam keeps offline.

| | |
|:--|:--|
| Schedule | `crm-backup.timer`: daily 02:30 Europe/Stockholm (± 10 min), `Persistent=true` |
| What | `pg_dump --format=custom` of `crm` (one snapshot, owners and grants included) as `crm_backup` (`BYPASSRLS`, read-only, `crm` database only), piped into `age` |
| Where | Storage Box (EU, see [hosting.md](hosting.md)), directory `crm/`: `crm-YYYYMMDD-HHMM.dump.age` (UTC time) + `.sha256` |
| Retention | 14 daily, 8 weekly, 6 monthly (`deploy/backup/prune.py`) |
| Status | `/var/lib/crm-backup/status.json`; `crm ops-status` warns when the last backup is older than 26 h |
| Failure | `systemctl --failed`, `journalctl --namespace=crm -u crm-backup`, `crm ops-status` (exit 1). No email (R1). |

**Where the keys live**

| Secret | Location |
|:--|:--|
| age **private** key (`AGE-SECRET-KEY-1…`) | Adam's password manager (and a printed copy). Never on the server. Without it the backups cannot be restored. |
| age public key (`age1…`) | `AGE_RECIPIENT` in `/etc/crm/backup.env` |
| `crm_backup` password | `PGPASSWORD` in `/etc/crm/backup.env` (0640 root:crm-backup) |
| Storage Box SSH key | `/etc/crm-backup/ssh_key` (0600 crm-backup), only on this server; the pinned host key in `/etc/crm-backup/known_hosts` |
| `/etc/crm/crm.env` (incl. `TOKEN_ENCRYPTION_KEYS`) | also in Adam's password manager. Without the Fernet keys, mailbox connections must be re-authorised, but no CRM data is lost. |

### Setting up backups (once, as root)

1. **Storage Box.** Order a Hetzner Storage Box in an EU location (Falkenstein or Nuremberg, Germany, or Helsinki, Finland) and note it in [hosting.md](hosting.md). Create a **sub-account** limited to the directory `crm` with SSH enabled.
2. **Keys.** On your own machine (not the server): `age-keygen -o crm-backup.key`; store the whole file in the password manager; the printed `age1…` public key is the recipient. On the server: `apt install age postgresql-client`; `useradd --system --no-create-home --shell /usr/sbin/nologin crm-backup`; `install -d -m 0750 -o crm-backup -g crm-backup /var/lib/crm-backup`; `install -d -m 0750 -o root -g crm-backup /etc/crm-backup`; `ssh-keygen -t ed25519 -N '' -f /etc/crm-backup/ssh_key` and `chown crm-backup: /etc/crm-backup/ssh_key` (ssh refuses a key others can read; `/etc/crm` itself is not readable for crm-backup); upload the public key to the sub-account (`.ssh/authorized_keys`, see Hetzner's docs); pin the host key: `ssh-keyscan -p 23 <sub-account host> > /etc/crm-backup/known_hosts` and compare its fingerprint with the one in the Hetzner console.
3. **Role.** `sudo -u postgres psql -d crm -f deploy/postgres/create_backup_role.sql` (prompts for the password); `crm_backup` is already in the pg_hba lines from `deploy/postgres/pg_hba.snippet`.
4. **Config.** `/etc/crm/backup.env`, mode 0640 root:crm-backup:
   ```
   PGHOST=127.0.0.1
   PGPORT=5432
   PGDATABASE=crm
   PGUSER=crm_backup
   PGPASSWORD=<password>
   AGE_RECIPIENT=age1...
   STORAGE_BOX_USER=<sub-account>
   STORAGE_BOX_HOST=<sub-account host>
   STORAGE_BOX_DIR=crm
   ```
5. **Units.**
   ```bash
   INSTANCE=crm envsubst '${INSTANCE}' < deploy/systemd/crm-backup.service.tmpl > /etc/systemd/system/crm-backup.service
   cp deploy/systemd/crm-backup.timer /etc/systemd/system/
   systemctl daemon-reload && systemctl enable --now crm-backup.timer
   systemctl start crm-backup.service && journalctl --namespace=crm -u crm-backup -n 20   # a first backup now
   ```
6. **Check.** `crm ops-status` shows the backup; `ls /tmp /var/lib/crm-backup` holds no dump (only `status.json`); on the Storage Box the file is ciphertext (`head -c 40` starts with `age-encryption.org/v1`).

### Restore drill (at least once, then twice a year)

```bash
sudo /var/www/crm/app/deploy/backup/crm-restore.sh crm-YYYYMMDD-HHMM.dump.age
```

Downloads the file and its checksum from the Storage Box (or takes a local path), verifies the checksum, asks for the age private key (paste the `AGE-SECRET-KEY-1…` line; it is not stored), decrypts in a pipe straight into `pg_restore` into the scratch database `crm_restore_drill`, runs the migration check against it (expect "no pending migrations"), and prints row counts per table next to production's. **Equal counts for the org-scoped tables prove that row-level security did not filter the backup.** Small differences in busy tables only mean production changed since the backup. The scratch database is dropped unless `--keep`.

Log every drill below.

| Date | File | Duration | Migration check | Row counts | By |
|:--|:--|:--|:--|:--|:--|
| _none yet_ | | | | | |

### Disaster recovery onto a new server

1. Provision the new server as in "Provisioning" above (steps 1–7; `create_db.sql` creates the roles and an empty `crm` database), but do not deploy yet.
2. Restore the latest backup into `crm` with owners and grants (as root):
   ```bash
   read -rsp 'age private key: ' key; echo
   printf '%s\n' "$key" | age --decrypt --identity - crm-YYYYMMDD-HHMM.dump.age \
     | sudo -u postgres pg_restore --dbname=crm --exit-on-error
   unset key
   ```
3. **GDPR:** before anyone can use the app, re-apply the erasure log (SEC epic): data erased after the backup was taken is back in the restored database. Backups expire with the retention above (at most about 6 months), and erased data leaves the backups with them.
4. Deploy (`deploy.sh crm`; pending migrations apply), restore `/etc/crm/crm.env` from the password manager, check `crm ops-status`, then set up backups again on the new server.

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
