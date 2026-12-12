# Environments: production and staging

Älgamo CRM runs as two instances on the same Hetzner server: production (`crm`) and an optional staging instance (`crm-staging`) for trying migrations, CSP changes, Graph scope changes and security drills (such as the Fernet key rotation) before they touch real customers or a partner organization's contacts. Staging mirrors production but holds **fictional data only** ([R2](../hard-rules.md#r2-no-real-data-in-the-repo)), has its own secrets, its own Entra app registration and only test mailboxes, and sits behind basic auth (#104). Provisioning and deploys: [operations.md](../operations.md). Isolation from the co-hosted app: [isolation.md](isolation.md).

## The two instances

| | Production | Staging |
|:--|:--|:--|
| URL | `https://crm.algamo.se` | `https://crm-staging.algamo.se`, basic auth for everything except `/api/health` |
| OS user, units | `crm`: `crm-api`, `crm-worker` (+ `crm-backup`, `crm-hostcheck`) | `crm-staging`: `crm-staging-api`, `crm-staging-worker` |
| Checkout, env file | `/var/www/crm/app`, `/etc/crm/crm.env` | `/var/www/crm-staging/app`, `/etc/crm-staging/crm-staging.env` |
| API port (127.0.0.1 only) | 8100 | 8101 |
| Postgres | database `crm` in the main cluster (port 5432) | database `crm_staging` in its **own** cluster (port 5433) |
| Redis | ACL user `crm` | its own ACL user and DB number, or its own `redis-server` (below) |
| Resource ceiling | `crm.slice`: `MemoryMax=1280M`, `CPUQuota=150%` | `crm_staging.slice`: `MemoryMax=512M`, `CPUQuota=25%` |
| Per-unit limits | API 768M / 100 %, worker 512M / 50 % | API 384M, worker 256M (the slice caps both together) |
| Journal namespace | `crm` (30 days, 1 GB) | `crm-staging` (14 days, 256 MB) |
| `APP_ENV`, test login | `production`, off (refuses to start with it on) | `staging`, on (`ENABLE_TEST_LOGIN=true`) |
| Data | real | fictional seed only: `crm db-seed --reset --size medium` |
| Backups | twice a day, encrypted, off-site ([operations.md](../operations.md#backup-och-återställning)) | **never** |
| Entra app registration | "Älgamo CRM" | "Älgamo CRM (staging)" ([entra-app.md](../security/entra-app.md)) |
| Mailboxes | users' own | [test mailboxes](#test-mailboxes) only |
| Headers | security headers, `X-Robots-Tag: noindex, nofollow`, disallow-all `robots.txt` | the same (same template and snippet) |

## Rules for staging

1. **Never restore a production dump into staging**, and never copy production rows into it: no `pg_dump crm | psql crm_staging`, no single company "to test with", no export from production imported on staging, no real spreadsheet uploaded to the import wizard.
2. **Fictional seed data only.** Fill it with `crm db-seed --reset --size medium` (below). Anything else typed in by hand is fictional too.
3. **Staging is never backed up.** `crm-backup` dumps only `crm`; no backup unit is installed for staging.
4. **Restore drills (#110) never use staging.** They run on the production cluster into a throwaway `crm_drill_<date>` database ([operations.md](../operations.md)); real data never leaves the production cluster.
5. **Test mailboxes only.** Never connect a working mailbox (an employee's, a shared inbox, a partner organization's member's): connecting one pulls real mail from customers and partners into staging.
6. **Own secrets.** No secret is shared with production; check with `deploy/check_env_distinct.sh` after every change to either env file.
7. **Never test login without basic auth.** `provision.sh crm-staging` always renders basic auth into the staging server block (it cannot be turned off by an environment variable), and the deploy's smoke test fails if `/` or `/api/test/login` answers without credentials. Behind basic auth nginx adds the gate header that staging's test login requires, so a process on the server that calls `127.0.0.1:8101` directly cannot use it either ([below](#access-control-basic-auth)).

If any of these is broken (a real mailbox was connected, a production row was copied), treat it as an incident ([incident-response.md](incident-response.md)): disconnect the mailbox, run `crm db-seed --reset --size medium` (it empties every table), and have the account owner remove the staging app's consent under their Microsoft account's apps.

## Recommended flow

1. Merge to `main` (CI green).
2. Deploy staging: `sudo -u crm-staging /var/www/crm-staging/app/deploy/deploy.sh crm-staging`. It applies the migrations, restarts, polls `/api/health`, checks the security headers and runs the smoke test.
3. Try the change on staging (and the drill, if there is one).
4. Deploy production: `sudo -u crm /var/www/crm/app/deploy/deploy.sh crm`.

## Access control: basic auth

The staging server block comes from the same nginx template as production ([nginx.md](nginx.md)). `provision.sh` sets `STAGING_BASIC_AUTH=1` for `crm-staging`, which keeps the template's `STAGING_BASIC_AUTH` blocks: `auth_basic` with `/etc/nginx/crm-staging.htpasswd` for the whole HTTPS server, and `auth_basic off` in `location = /api/health` only, so the deploy's health poll and the external monitor need no password. For production the blocks are removed, so its rendered config is unchanged. Port 80 (ACME challenge and the redirect) has no auth. Until the password file exists, nginx refuses every request except `/api/health`.

The password file holds SHA-512 crypt hashes (`$6$…`, checked by nginx through the system's `crypt()`), one user per line: one for the people who use staging (`staging-operator`) and one for the deploy's smoke test (`smoke-runner`), so either can be changed alone. Create it on the server (`openssl passwd -6` prompts twice and prints only the hash):

```bash
sudo install -m 0640 -o root -g www-data /dev/null /etc/nginx/crm-staging.htpasswd   # first time only: empties the file
printf 'staging-operator:%s\n' "$(openssl passwd -6)" | sudo tee -a /etc/nginx/crm-staging.htpasswd >/dev/null
printf 'smoke-runner:%s\n' "$(openssl passwd -6)" | sudo tee -a /etc/nginx/crm-staging.htpasswd >/dev/null
sudo nginx -t && sudo systemctl reload nginx
```

Then put the smoke user's password in the staging env file, without quotes: `STAGING_BASIC_AUTH=smoke-runner:<password>` in `/etc/crm-staging/crm-staging.env`. `deploy.sh` reads it from there and passes it to the header check and the smoke test by variable name; the app ignores it. Keep both passwords in the offline copy ([secrets.md](../secrets.md#inventory), OFF). To change one, delete its line and add it again.

**The gate.** uvicorn listens on `127.0.0.1:8101`, where any process on the server could reach it without passing nginx. So nginx also sends `X-CRM-Staging-Gate: <secret>` to the app on every request that passed basic auth (`/etc/nginx/crm-staging-gate.conf`, `0600 root:root`, included in the staging-only block), and on staging `/api/test/login` answers 403 to any request without that secret (`STAGING_GATE_SECRET` in the staging env file; unset, test login refuses everything). nginx replaces a gate header sent by a client. `provision.sh crm-staging` generates the secret once and writes it to both places; restart `crm-staging-api` after the first run. To rotate, delete the file and the env line, run `provision.sh crm-staging` again, reload nginx and restart `crm-staging-api`. Security review 2026-12-12.

Microsoft Graph cannot pass basic auth, so change notifications (#84) never reach staging: subscribing fails and polling does the work. Browsers resend the credentials on the Microsoft sign-in redirect back to staging, so sign-in works.

## Data: fictional seed only

```bash
sudo -u crm-staging /var/www/crm-staging/app/deploy/crm-cli.sh crm-staging db-seed --reset --size medium
```

`--size medium` (not `--profile`) gives each seeded organization 300 companies and 1 200 people ([seeding.md](../seeding.md)): "Demo Programvara AB" (a SaaS seller with demo-led sales), "Exempel Bygg & Service AB" and "Demo Partnerförening" (many members and a sponsorship pipeline), with names containing å/ä/ö, reserved-domain emails, PTS fiction phone numbers and invalid organisationsnummer. The command refuses production and needs `SEED_USER_PASSWORD` on staging. Every pipeline stage has at least one deal, and each organization's Papperskorg has deleted records with history ([seeding.md](../seeding.md)). Seeded follow-ups come with #100.

Seed again after a drill that changed data, or whenever staging should start clean.

## Test mailboxes

Staging may only connect these mailboxes. They are dedicated test accounts that receive fictional mail only (sent between the test accounts or written by the operator, never forwarded real mail). The list names roles, not people; the addresses and passwords are in the offline copy (OFF).

| Mailbox | Account type | Used for |
|:--|:--|:--|
| `crm-test@` in Älgamo's Microsoft 365 | work account with an Exchange Online mailbox, no other role | Sign in with Microsoft on staging, "Anslut Outlook", drafts, sync, send and reply detection |
| `crm-test2@` in Älgamo's Microsoft 365 | as above | the "customer" side: replies, out-of-office and bounces to and from `crm-test@` |
| A personal Microsoft test account (outlook.com), created only for this | personal account | the personal-account sign-in and mail paths |

Add a row here before connecting any other test mailbox. A mailbox of a real person, a shared inbox or anything that has received real mail is never added.

## Resource isolation

The staging units run as `crm-staging` in `crm_staging.slice` with the journal namespace `crm-staging` (`deploy/systemd/crm_staging.slice`, `journald@crm-staging.conf`, installed by `provision.sh crm-staging`). The slice is named with an underscore on purpose: in systemd a dash means nesting, so `crm-staging.slice` would sit **inside** `crm.slice` and a runaway test would eat into production's ceiling. `crm_staging.slice` is a sibling, well below it, so staging can starve neither production nor the co-hosted app. The host check (`crm-hostcheck`) is installed for production only: it runs as `crm`, inside `crm.slice`.

The staging Postgres cluster is not in any CRM slice. Keep it small (for example `shared_buffers = 64MB` in `/etc/postgresql/16/crm_staging/postgresql.conf`).

Check (expected values on the right):

```bash
systemctl show crm-staging-api crm-staging-worker -p User,Slice      # crm-staging, crm_staging.slice
systemctl show crm_staging.slice -p MemoryMax,CPUQuotaPerSecUSec      # 536870912 (512M), 250ms (25 %)
journalctl --namespace=crm-staging -u crm-staging-api -n 5            # staging's log lines
journalctl --namespace=crm -u crm-staging-api -n 5                     # nothing
```

## Database separation

The migrations grant to `crm_app` by name and roles are cluster-wide, so staging has its own cluster (port 5433) with its own `crm_owner`, `crm_app`, `crm_readonly` (same names, different passwords) and the database `crm_staging`. In `/etc/postgresql/16/crm_staging/pg_hba.conf`, directly below `local all postgres peer`, use the lines of `deploy/postgres/pg_hba.snippet` with `crm_staging` in place of the database `crm`:

```
host    crm_staging  crm_owner,crm_app,crm_backup,crm_readonly 127.0.0.1/32 scram-sha-256
host    crm_staging  crm_owner,crm_app,crm_backup,crm_readonly ::1/128      scram-sha-256
local   all          crm_owner,crm_app,crm_backup,crm_readonly              reject
host    all          crm_owner,crm_app,crm_backup,crm_readonly all          reject
local   crm_staging  all                                                    reject
host    crm_staging  all                                       all          reject
```

`provision.sh crm-staging` applies `deploy/postgres/hardening.sql` on port 5433. Then check from both sides. `crm ops-check-isolation` with each instance's own credentials:

```bash
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm ops-check-isolation
sudo -u crm-staging /var/www/crm-staging/app/deploy/crm-cli.sh crm-staging ops-check-isolation
```

and the two cross attempts, each with one instance's runtime credentials against the other's cluster and database (run as root; they print only the error):

```bash
# Staging's crm_app against production's crm: rejected
sudo bash -c 'set -a; . /etc/crm-staging/crm-staging.env; psql "${DATABASE_URL/:5433\/crm_staging/:5432/crm}" -c "select 1"'
# Production's crm_app against staging's crm_staging: rejected
sudo bash -c 'set -a; . /etc/crm/crm.env; psql "${DATABASE_URL/:5432\/crm/:5433/crm_staging}" -c "select 1"'
```

Expected for both: `FATAL:  password authentication failed for user "crm_app"`. A connection, or a `select` result, means the passwords are shared: change one and run `check_env_distinct.sh`.

## Redis

Both instances use the key prefix `crm:`, so staging must never use production's DB number. Redis ACLs restrict keys, not DB numbers: an ACL user for staging could still `SELECT` production's DB, where some keys name email addresses (mail backfill). The safe setup is therefore a separate `redis-server` for staging ([isolation.md](isolation.md#redis-option-b): unix socket owned by `crm-staging`, `port 0`, small `maxmemory`, `noeviction`) with `REDIS_URL=unix://...` in the staging env file. The minimum is an ACL user of its own (another name and password than `crm`) on a DB number nobody else uses, with the residual risk above accepted and recorded.

## Secrets

Staging has its own `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEYS`, database passwords, Redis password, `MICROSOFT_CLIENT_ID` / `MICROSOFT_CLIENT_SECRET` (its own app registration), `GDPR_SUPPRESSION_KEY`, `SEED_USER_PASSWORD` and `STAGING_BASIC_AUTH` ([secrets.md](../secrets.md#inventory)). Prove it after every change to either env file:

```bash
sudo /var/www/crm/app/deploy/check_env_distinct.sh
```

It reads `/etc/crm/crm.env` and `/etc/crm-staging/crm-staging.env` without sourcing them, keeps only SHA-256 fingerprints, and prints one line per variable name: `same`, `different`, `unset (…)` or `only in …`, never a value or a fingerprint, so the output can be pasted into an issue. It compares the passwords inside the database and Redis URLs (not the whole URL, which differs anyway) and every key of the Fernet keyring (one shared key is `same`). Exit code 1 when any secret is `same`. `unset` is reported but does not fail (for example `GDPR_SUPPRESSION_KEY` before it is set); every secret should read `different` before staging is used for drills.

## Smoke test

`scripts/smoke.py` (standard library only) checks a running instance with test login:

```bash
STAGING_BASIC_AUTH=smoke-runner:... python3 scripts/smoke.py --base-url https://crm-staging.algamo.se --basic-auth-env STAGING_BASIC_AUTH
```

1. `/api/health` answers 200 `ok` without credentials.
2. With `--basic-auth-env`: `/` and `/api/test/login` answer 401 without credentials.
3. `/` (the app shell) loads.
4. Test login as the first seeded owner (`--email` to change) sets a session.
5. The user's organization's Företag list answers 200.
6. Sign out.

`deploy.sh crm-staging` runs it after the health poll and the header check, and fails the deploy (with the rollback command) if a step fails. On a fresh staging the first deploy fails at step 4 until the database is seeded; seed, then run the deploy again.

## Verification record

| Check | Result | Date |
|:--|:--|:--|
| `curl -sI https://crm-staging.algamo.se/` → 401 with `WWW-Authenticate: Basic`, the security headers and `X-Robots-Tag: noindex, nofollow`; `/api/health` → 200 without credentials | | |
| `systemctl show` and `journalctl --namespace=crm-staging` as above | | |
| Both `ops-check-isolation` runs all OK; both cross `psql` attempts rejected | | |
| `check_env_distinct.sh`: every secret `different` | | |
| `deploy.sh crm-staging` applied the migrations and passed the smoke test | | |
| Sign-in with a test Microsoft account on staging, through the staging app registration | | |
