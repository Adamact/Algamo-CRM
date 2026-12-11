# Monitoring

What tells the operator that something is wrong, before a user notices (#105). The CRM never sends alert email itself (R1): an external EU-hosted monitor does.

## What is watched

| What | How | Alert when |
|:--|:--|:--|
| The app answers | The external monitor checks `https://crm.algamo.se/api/health` every 3 minutes from at least 2 locations | 2 consecutive failures (any non-200) |
| TLS certificate | The external monitor's certificate check | expiry within 14 days (a failed certbot renewal) |
| The worker and Redis | The `heartbeat` cron job (every minute) pings its heartbeat URL | ping overdue (5 minutes) |
| Each scheduled job | `@job_heartbeat` pings the job's URL after every successful run: `mail_sync`, `token_refresh` (MAIL), `followup_due` (FUP), `retention_scan` (#117), `membership_expiry` (#32), `daily_notifications` (#96), `quote_expiry` (#121), `consent_ip_purge` (#138), `api_housekeeping` (#136) as they land | ping overdue (twice the job's interval) |
| The host | `crm-hostcheck.timer` (every 10 minutes) checks disk (`/` and the Postgres volume below 85 %), available memory and that `crm-api` and `crm-worker` are active, and pings only when all is fine | ping overdue (20 minutes) |
| Backups | The backup script pings its own URL (`/etc/crm/backup.env`, #110) | ping overdue (14 hours: backups run twice a day) |

`/api/health` returns 200 `ok` (database and Redis up), 200 `degraded` (Redis down: jobs wait, the app works) or 503 (database down). It holds no counts and no organization, user or record data, and is never cached.

## Configuration

- Heartbeat URLs per job go in `HEARTBEAT_URLS` in `/etc/crm/crm.env` as JSON, e.g. `{"heartbeat": "https://<monitor>/ping/<id>"}`. The host check's URL goes in `/etc/crm/hostcheck.env` (`HOSTCHECK_URL=...`). The URLs are unguessable: keep them in the env files and the offline copy ([secrets.md](../secrets.md#inventory), OFF) only.
- The monitoring provider, its EU data location and what it receives (URLs and timings only, no personal data) are recorded in [hosting.md](../hosting.md).

## On the server

- `crm ops-status`: last deploy, last backup, and one line per job ("Senast lyckad", OK / Försenad / Fel). Exit code 1 on any warning.
- Job heartbeats live in the `job_heartbeats` table (job names and times only).
- Repeated requests for other organizations' records: `journalctl --namespace=crm -u crm-api -g security.cross_org_denied`. Each line has the user id, the organization of the session, the route template and the requested ids. It is written for any 404 on an organization's route, since the API cannot tell another organization's record from a missing one without looking outside the caller's organization.

## Logs carry ids, not people

Logs identify requests, users and organizations by id only. On top of the key list in `src/crm/core/logging.py` (email, name, subject, display_name, tokens, ...), `src/crm/core/scrub.py` replaces email addresses (Unicode and IDN too), personnummer and tokens in any text. Database errors keep only their sqlstate, constraint and table. Microsoft Graph errors are logged with status, error code and request ids, never a body (`log_graph_error`). A 422 response lists only field locations and error types, never the submitted values.

## Maintenance

Pause the external monitor's checks (or set a maintenance window there) before planned work, and resume them afterwards. Stopping `crm-worker` without pausing raises the heartbeat alert within about 5 minutes, which is also how to test it.

## Manual checks (record the date)

| Check | Result | Date |
|:--|:--|:--|
| External uptime check and certificate check configured, EU location recorded in hosting.md | | |
| `systemctl stop crm-worker` raises the heartbeat alert within 15 minutes | | |
| `systemctl stop crm-api` raises the host check alert | | |
