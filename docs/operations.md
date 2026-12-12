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
3. **Provision.** Clone the repo as root (e.g. `/root/algamo-crm`; root-owned, not the app checkout) and run:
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

**Backup and restore tools.** `deploy/provision.sh crm` also installs the backup and restore scripts, `prune.py`, `scripts/verify_restore.py`, `src/crm/core/migrate.py`, a Python 3.11 and a venv with only the locked psycopg wheels, root-owned, in `/usr/local/lib/crm-tools` (`deploy/backup/install-tools.sh`; security review 2026-12-12). They run as root, `postgres` and `crm-backup`, so they never run from `/var/www/crm/app`, which the `crm` user can write. When a deploy changes any of those files, update the tools from root's clone: `cd /root/algamo-crm && git pull && sudo deploy/backup/install-tools.sh`. The restore drill says so when its copy differs from the deployed code.

A server set up before this change, once, as root from root's clone: `sudo deploy/backup/install-tools.sh`, render `crm-backup.service` again ([step 5](#setting-up-backups-once-as-root)), `systemctl daemon-reload`, then `systemctl start crm-backup.service` and check its journal.

The frontend is built on the server. `npm ci --ignore-scripts && npm run build` peaks at a few hundred MB; if the server runs short of memory during deploys, build in CI and copy `frontend/dist` instead (a follow-up).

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

Optional; fictional data only, **never restored from a production backup** (R2). The rules, the basic auth in front of it, its own slice, journal, secrets and Entra registration, the test mailboxes and the smoke test are in [ops/environments.md](ops/environments.md) (#104).

The migrations grant privileges to the role `crm_app` by name, and roles are cluster-wide, so staging cannot get its own roles in the production cluster. Give it its own cluster instead:

```bash
sudo pg_createcluster 16 crm_staging --port 5433 --start
sudo -u postgres psql -p 5433 -v db=crm_staging -f deploy/postgres/create_db.sql
sudo deploy/provision.sh crm-staging
```

The env file skeleton already points at port 5433 and sets `ENABLE_TEST_LOGIN=true`. Fill in its own `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEYS`, database and Redis passwords ([environments.md](ops/environments.md#redis)), `SEED_USER_PASSWORD`, the staging app registration's Microsoft settings and `STAGING_BASIC_AUTH`; create `/etc/nginx/crm-staging.htpasswd` ([environments.md](ops/environments.md#access-control-basic-auth)); run `sudo deploy/check_env_distinct.sh`; then deploy, seed and deploy again:

```bash
sudo -u crm-staging /var/www/crm-staging/app/deploy/deploy.sh crm-staging   # first time: stops at the smoke test (not seeded yet)
sudo -u crm-staging /var/www/crm-staging/app/deploy/crm-cli.sh crm-staging db-seed --reset --size medium
sudo -u crm-staging /var/www/crm-staging/app/deploy/deploy.sh crm-staging   # now passes the smoke test
```

The app shows the "Testmiljö – endast påhittad data" banner on staging. Only the [test mailboxes](ops/environments.md#test-mailboxes) may be connected.

## Backup och återställning

Twice a day the `crm` database is dumped, encrypted and copied off the server to a Hetzner Storage Box in the EU. The server can write backups but cannot read them: they are encrypted with [age](https://age-encryption.org/) to a public key whose private key Adam keeps offline.

**Targets (#110).** RPO 12 hours or less: two dumps a day. RTO 4 hours or less: a full restore, verified. Retention: dump files for 30 days plus 7 days of Storage Box snapshots, so erased personal data is gone from every backup within about 37 days (the DPA says "inom 40 dagar"). There are no weekly or monthly copies. `crm_staging` is never backed up (fictional data). WAL archiving and point-in-time recovery are per cluster and would include the other app's database, so they are out of scope.

| | |
|:--|:--|
| Schedule | `crm-backup.timer`: 02:30 and 14:30 Europe/Stockholm (± 10 min), `Persistent=true` |
| What | `pg_dump --format=custom` of `crm` (one snapshot, owners and grants included) as `crm_backup` (`BYPASSRLS`, read-only, `crm` database only), piped into `age` |
| Where | Storage Box (EU, see [hosting.md](hosting.md)), directory `crm/`: `crm-YYYYMMDD-HHMM.dump.age` (UTC time) + `.sha256` |
| Retention | Every dump younger than 30 days; older ones are deleted on each run (`deploy/backup/prune.py`; the newest always stays). The Storage Box keeps 7 daily snapshots on top |
| Uploaded files | `/var/lib/crm/files/` (#122: quote PDFs, each already encrypted by the app with its own key, which is in the database), as `crm-YYYYMMDD-HHMM.files.tar.age` + `.sha256` from the same run as the dump; pruned with the dumps (the newest of each kind always stays); skipped while the directory does not exist |
| Erasure journal | The files in `/var/lib/crm/gdpr-journal/` (#116), encrypted to the same age key, in `crm/journal/`; never pruned; skipped while the directory does not exist |
| Read access | `crm-backup` reads both directories through ACLs that `deploy/provision.sh crm` sets (traverse on `/var/lib/crm`, read with a default ACL below). Run it again after creating the `crm-backup` user. A run that cannot look into `/var/lib/crm` fails after the dump is uploaded ("cannot look into …") instead of skipping the files and the journal as if they did not exist. The app writes those files 0640 so the ACL takes effect: a 0600 file gets an ACL mask of nothing, which made every backup after the first erasure fail before this was fixed (security review 2026-12-12) |
| Heartbeat | `BACKUP_HEARTBEAT_URL` in `/etc/crm/backup.env` is pinged after a complete run; the external monitor alerts when it stays away for 14 hours ([monitoring.md](ops/monitoring.md)) |
| Status | `/var/lib/crm-backup/status.json`; `crm ops-status` warns when the last backup is older than 14 h |
| Log | File names, sizes and durations only |
| Failure | `systemctl --failed`, `journalctl --namespace=crm -u crm-backup`, `crm ops-status` (exit 1). No email (R1). |

**Where the keys live**

| Secret | Location |
|:--|:--|
| age **private** key (`AGE-SECRET-KEY-1…`) | The operator's offline copy, an encrypted USB stick ([secrets.md](secrets.md#inventory), OFF), and a printed copy. Never on the server. Without it the backups cannot be restored. |
| age public key (`age1…`) | `AGE_RECIPIENT` in `/etc/crm/backup.env` |
| `crm_backup` password | `PGPASSWORD` in `/etc/crm/backup.env` (0640 root:crm-backup) |
| Storage Box SSH key | `/etc/crm-backup/ssh_key` (0600 crm-backup), only on this server; the pinned host key in `/etc/crm-backup/known_hosts` |
| `/etc/crm/crm.env` (incl. `TOKEN_ENCRYPTION_KEYS`) | also in the operator's offline copy (OFF). Without the Fernet keys, mailbox connections must be re-authorised, but no CRM data is lost. |

### Setting up backups (once, as root)

1. **Storage Box.** Order a Hetzner Storage Box in an EU location (Falkenstein or Nuremberg, Germany, or Helsinki, Finland) and note it in [hosting.md](hosting.md). Create a **sub-account** limited to the directory `crm` with SSH enabled, and use it instead of the main account: its SSH key sees nothing outside `crm/` and cannot delete the box's snapshots, so a compromised server cannot wipe the backups. In the Hetzner console, enable **automatic snapshots** for the box: daily, keep 7. Then try to delete a snapshot with the sub-account (it must fail) and record the attempt in the checks table below.
2. **Keys.** On your own machine (not the server): `age-keygen -o crm-backup.key`; store the whole file in the offline copy (OFF) and print it; the printed `age1…` public key is the recipient. On the server: `apt install age postgresql-client`; `useradd --system --no-create-home --shell /usr/sbin/nologin crm-backup`; `install -d -m 0750 -o crm-backup -g crm-backup /var/lib/crm-backup`; `install -d -m 0750 -o root -g crm-backup /etc/crm-backup`; `ssh-keygen -t ed25519 -N '' -f /etc/crm-backup/ssh_key` and `chown crm-backup: /etc/crm-backup/ssh_key` (ssh refuses a key others can read; `/etc/crm` itself is not readable for crm-backup); upload the public key to the sub-account (`.ssh/authorized_keys`, see Hetzner's docs); pin the host key: `ssh-keyscan -p 23 <sub-account host> > /etc/crm-backup/known_hosts` and compare its fingerprint with the one in the Hetzner console.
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
   BACKUP_HEARTBEAT_URL=<the monitor's ping URL for backups>
   ```
5. **Units.** The unit runs `/usr/local/lib/crm-tools/crm-backup.sh`, installed by `deploy/provision.sh crm` (or `deploy/backup/install-tools.sh`) from root's clone:
   ```bash
   sudo deploy/backup/install-tools.sh   # if provision.sh has not run since this change
   INSTANCE=crm envsubst '${INSTANCE}' < deploy/systemd/crm-backup.service.tmpl > /etc/systemd/system/crm-backup.service
   cp deploy/systemd/crm-backup.timer /etc/systemd/system/
   systemctl daemon-reload && systemctl enable --now crm-backup.timer
   systemctl start crm-backup.service && journalctl --namespace=crm -u crm-backup -n 20   # a first backup now
   ```
6. **Check.** `crm ops-status` shows the backup; `ls /tmp /var/lib/crm-backup` holds no dump (only `status.json`); on the Storage Box the file is ciphertext (`head -c 40` starts with `age-encryption.org/v1`).

7. **Other backups of the same data.** If the server has any cluster-wide backup that includes the `crm` database (a provider snapshot of the whole server, a `pg_dumpall` job of the other app), it must obey the same 30-day limit. Check, and record the result in the table below.

| Check | Result | Date |
|:--|:--|:--|
| Two encrypted dumps per day arrive in the sub-account's `crm/` directory | | |
| Nothing older than 30 days remains on the box after a run | | |
| Automatic snapshots are on, 7 days; the sub-account could not delete one | | |
| Disabling the timer for a day raised the heartbeat alert | | |
| An uploaded journal file decrypts with the offline identity (`age -d`), once #116 writes one | | |
| No other backup keeps the `crm` database longer than 30 days | | |

### Restore drill (once with this setup, then every quarter)

```bash
sudo /usr/local/lib/crm-tools/crm-restore.sh crm-YYYYMMDD-HHMM.dump.age --verify
```

The drill runs **on the production cluster**: real data never leaves the production server, never goes to staging or a laptop. The script downloads the file and its checksum from the Storage Box (or takes a local path), verifies the checksum, asks for the age private key (paste the `AGE-SECRET-KEY-1…` line; it is not stored), decrypts in a pipe straight into `pg_restore` into the throwaway database `crm_drill_<date>`, runs the migration check against it (expect "no pending migrations"), and prints row counts per table next to production's. Small differences in busy tables only mean production changed since the backup.

With `--verify` it then runs `scripts/verify_restore.py` as `crm_readonly`, one organization at a time through row-level security:

- the restored schema is at the code's latest migration;
- per organization and table, the restore holds at least the rows production had at the restore point (the UTC time in the file name);
- SHA-256 checksums of 10 random rows per organization equal production's. Rows production changed after the restore point are skipped. Only hashes are compared and nothing but table names, counts and times is printed;
- the latest audit-log time per organization, for both databases.

`verify-restore: OK` and exit code 0 mean the drill passed; a `PROBLEM:` line and exit code 1 mean it did not. The drill database is dropped unless `--keep`. Put a reminder in the calendar for the next quarter.

Log every drill below: no data, only these facts.

| Date | File (dump age) | Duration (RTO 4 h) | Verification | Problems found | Drill database dropped | By |
|:--|:--|:--|:--|:--|:--|:--|
| _none yet_ | | | | | | |

### Full restore of production

When the whole database must go back to a backup (corruption, ransomware, a destructive mistake that touched every organization).

1. Stop the app: `systemctl stop crm-api crm-worker`.
2. Restore into a new database, with owners and grants (as root):
   ```bash
   sudo -u postgres psql -c "create database crm_restore owner crm_owner"
   read -rsp 'age private key: ' key; echo
   printf '%s\n' "$key" | age --decrypt --identity - crm-YYYYMMDD-HHMM.dump.age \
     | sudo -u postgres pg_restore --dbname=crm_restore --exit-on-error
   unset key
   ```
3. If the deployed code is newer than the dump, apply the pending migrations to `crm_restore` with `crm db-migrate` (as `crm_owner`).
4. Swap: `alter database crm rename to crm_old_<date>;` then `alter database crm_restore rename to crm;` (no connections may be open: the units are stopped).
   Put back the uploaded files from **the same run** (a file's key is in that dump; a file without its row is deleted by the next daily sweep, a row without its file answers 410):
   ```bash
   mv /var/lib/crm/files /var/lib/crm/files.old-<date>
   install -d -m 0700 -o crm -g crm /var/lib/crm/files
   read -rsp 'age private key: ' key; echo
   printf '%s\n' "$key" | age --decrypt --identity - crm-YYYYMMDD-HHMM.files.tar.age \
     | sudo -u crm tar --extract --file=- --directory=/var/lib/crm/files
   unset key
   sudo deploy/provision.sh crm   # the backup user's ACLs again
   ```
   Delete `files.old-<date>` together with `crm_old_<date>`.
5. `systemctl start crm-api crm-worker`, check `/api/health` and `crm ops-status`, and run `scripts/verify_restore.py --restored "dbname=crm ..." --org <id>` (without `--production`) for a count per organization.
6. Do the steps in "After any restore" below.
7. Drop `crm_old_<date>` only after the organizations have confirmed that their data looks right.

### Restoring a single organization

One organization's mistake must never roll back the others. Nothing here touches another organization's rows.

1. Restore the dump into a temporary database on the production cluster (as the drill does: `sudo /usr/local/lib/crm-tools/crm-restore.sh <file> --keep`).
2. In the temporary database, export that organization's rows and their history, table by table in dependency order (parents before children: `organizations` and settings, then `companies`, `people`, `deals`, their child tables, then `record_events`):
   ```sql
   COPY (SELECT * FROM companies WHERE organization_id = '<org id>') TO '/var/lib/crm-restore/companies.copy';
   ```
   Keep the files in a root-only directory on the server and delete them afterwards.
3. Review what is going back: usually only the tables and rows the mistake touched, not everything.
4. Import into production **in one transaction with `app.org_id` set to that organization**, so row-level security refuses any row of another organization:
   ```sql
   BEGIN;
   SELECT set_config('app.org_id', '<org id>', true), set_config('app.actor_type', 'system', true), set_config('app.source', 'system', true);
   -- per table: load into a temporary table, then INSERT ... ON CONFLICT (id) DO UPDATE for the reviewed rows
   COMMIT;
   ```
5. Check row counts for the other organizations before and after (`verify_restore.py` without `--production` prints them): they must be unchanged.
6. Drop the temporary database, delete the export files, and do the steps in "After any restore" for that organization.

Rehearse this once on fictional data (local or staging seed): restore one organization and compare the row counts of two others before and after. Record it in the drill log.

### After any restore

1. **Replay GDPR erasures.** Data erased after the restore point is back. Run `sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm gdpr-replay-erasures --since <restore point>` before anyone uses the app. It reads the erasure journal in `/var/lib/crm/gdpr-journal/` (on a new server, first download and decrypt `crm/journal/` from the Storage Box into that directory), erases those people again and re-inserts their suppressions, and deletes again any offboarded organization the restore brought back (#118); it is safe to run twice ([gdpr.md](security/gdpr.md#erasure-journal-and-restores)).
2. **Record it in the audit log** of every affected organization:
   ```bash
   sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm ops-record-restore \
     --org <org id> [--org <org id> ...] --restore-point 2026-12-01T01:30:00Z --operator "<your name>"
   ```
   This writes one `ops.restore` entry per named organization (restore point and operator) and none for the others. An unknown id records nothing.
3. **Tell the affected organizations** which window of changes was lost (from the restore point until the restore). Write it from your own mail client: the CRM sends nothing (R1).
4. **Mailbox sync.** The restored delta tokens may be older than the mailboxes' state. Sync resumes from them: some messages are fetched again and deduplicated. No action needed; expect one slower sync run.

### Disaster recovery onto a new server

1. Provision the new server as in "Provisioning" above (steps 1–7; `create_db.sql` creates the roles and an empty `crm` database), but do not deploy yet.
2. Restore the latest backup into `crm` with owners and grants (as root):
   ```bash
   read -rsp 'age private key: ' key; echo
   printf '%s\n' "$key" | age --decrypt --identity - crm-YYYYMMDD-HHMM.dump.age \
     | sudo -u postgres pg_restore --dbname=crm --exit-on-error
   unset key
   ```
3. Deploy (`deploy.sh crm`; pending migrations apply), restore `/etc/crm/crm.env` from the offline copy (OFF), check `crm ops-status`.
4. Do the steps in "After any restore": erasures first, before anyone can use the app. Backups expire after 30 days (plus 7 days of snapshots), and erased data leaves the backups with them.
5. Set up backups again on the new server.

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
