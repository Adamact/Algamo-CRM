# Monitoring

What tells the operator that something is wrong, before a user notices (#105). The CRM never sends alert email itself (R1): an external EU-hosted monitor does. The monitor is **Oh Dear** (Belgium), chosen by the owner on 2026-12-13 ([ADR 0002](../adr/0002-uptime-monitor.md)).

## What is watched

| What | How | Alert when |
|:--|:--|:--|
| The app answers | The external monitor checks `https://crm.algamo.se/api/health` every 3 minutes from at least 2 locations | 2 consecutive failures (any non-200) |
| TLS certificate | The external monitor's certificate check | expiry within 14 days (a failed certbot renewal) |
| The worker and Redis | The `heartbeat` cron job (every minute) pings its heartbeat URL | ping overdue (5 minutes) |
| Each scheduled job | `@job_heartbeat` pings the job's URL after every successful run (the full list is under [Set up in Oh Dear](#set-up-in-oh-dear)) | ping overdue (see the grace times there) |
| The host | `crm-hostcheck.timer` (every 10 minutes) checks disk (`/` and the Postgres volume below 85 %), available memory and that `crm-api` and `crm-worker` are active, and pings only when all is fine | ping overdue (20 minutes) |
| Backups | The backup script pings its own URL (`/etc/crm/backup.env`, #110) | ping overdue (14 hours: backups run twice a day) |

`/api/health` returns 200 `ok` (database and Redis up), 200 `degraded` (Redis down: jobs wait, the app works) or 503 (database down). It holds no counts and no organization, user or record data, and is never cached.

## Configuration

- Heartbeat URLs per job go in `HEARTBEAT_URLS` in `/etc/crm/crm.env` as JSON, e.g. `{"heartbeat": "https://<monitor>/ping/<id>"}`. The host check's URL goes in `/etc/crm/hostcheck.env` (`HOSTCHECK_URL=...`). The URLs are unguessable: keep them in the env files and the offline copy ([secrets.md](../secrets.md#inventory), OFF) only.
- The monitoring provider, its EU data location and what it receives (URLs and timings only, no personal data) are recorded in [hosting.md](../hosting.md).

## Set up in Oh Dear

The owner creates these in the Oh Dear account (Solo plan: 2 sites, 20 cron monitors pooled). Turn on MFA for the account first ([operator-hardening.md](operator-hardening.md)).

**Site `https://crm.algamo.se`**

- Uptime: URL `https://crm.algamo.se/api/health`, expected status 200, checked every minute (Oh Dear verifies a failure from a second location). Notify after 2 consecutive failures.
- Certificate health: warn **14 days** before expiry. Oh Dear defaults to 7 for Let's Encrypt, so set it by hand.
- Notifications: email to the operator and phone push through ntfy or Pushover. Send a test notification.
- Leave out the other checks (broken links, mixed content, DNS, Lighthouse and so on), or switch them off. They are not needed.

**Cron monitors.** One per row. Times are Europe/Stockholm: set the time zone on every monitor. A frequency means "a ping at least this often"; a cron expression means "a ping after this run". The grace time is how late a ping may be before Oh Dear alerts. Copy each monitor's ping URL into the env file in the last column, and into the offline copy ([secrets.md](../secrets.md#inventory), OFF). `HEARTBEAT_URLS` is one JSON object, keyed by the job name in the first column: `{"heartbeat": "https://ping.ohdear.app/...", "mail_sync": "https://ping.ohdear.app/..."}`.

<!-- heartbeat-monitors: tests/unit/test_monitoring_doc.py checks this table against the code -->
| Name | What it proves | Schedule | Grace | URL goes in |
|:--|:--|:--|:--|:--|
| `heartbeat` | The worker runs and reaches Redis and Postgres | every 1 minute | 4 minutes | `HEARTBEAT_URLS` |
| `mail_sync` | Mailboxes sync (sent and reply detection) | every 15 minutes | 15 minutes | `HEARTBEAT_URLS` |
| `calendar_sync` | Calendars sync | every 45 minutes | 45 minutes | `HEARTBEAT_URLS` |
| `mail_subscriptions` | Graph change notifications are renewed | every 60 minutes | 60 minutes | `HEARTBEAT_URLS` |
| `followup_due` | Follow-ups become due | every 10 minutes | 10 minutes | `HEARTBEAT_URLS` |
| `daily_notifications` | Notifications are generated | every 15 minutes | 15 minutes | `HEARTBEAT_URLS` |
| `outreach_batch_resume` | Interrupted outreach batches (Utskick) resume | every 5 minutes | 5 minutes | `HEARTBEAT_URLS` |
| `support_access_expiry` | Expired support access is written to the audit log | every 5 minutes | 5 minutes | `HEARTBEAT_URLS` |
| `webhook_dispatch` | Outgoing webhooks are delivered | every 5 minutes | 5 minutes | `HEARTBEAT_URLS` |
| `esp_sync` | Newsletter lists in the ESP follow opt-outs, suppressions and erasures (#141) | every 1 minute | 4 minutes | `HEARTBEAT_URLS` |
| `membership_expiry` | Memberships end on their "Åtkomst till och med" date | every 60 minutes | 60 minutes | `HEARTBEAT_URLS` |
| `quote_expiry` | Sent quotes expire and get their reminders | cron `0 6 * * *` | 60 minutes | `HEARTBEAT_URLS` |
| `org_purge` | Organizations past their offboarding grace period are deleted | cron `50 2 * * *` | 60 minutes | `HEARTBEAT_URLS` |
| `import_retention` | Stale import drafts expire and committed staging data is purged | cron `15 3 * * *` | 60 minutes | `HEARTBEAT_URLS` |
| `retention_scan` | Retention rules are applied (GDPR) | cron `30 3 * * *` | 60 minutes | `HEARTBEAT_URLS` |
| `inbound_purge` | Form submission payloads older than 90 days are cleared | cron `40 3 * * *` | 60 minutes | `HEARTBEAT_URLS` |
| `consent_ip_purge` | IP addresses of consents withdrawn or expired over 24 months ago are cleared | cron `45 3 * * *` | 60 minutes | `HEARTBEAT_URLS` |
| `api_housekeeping` | Public API idempotency keys older than 24 hours are deleted | cron `25 4 * * *` | 60 minutes | `HEARTBEAT_URLS` |
| host check | Disk, memory, `crm-api` and `crm-worker` on the server | every 10 minutes | 10 minutes | `HOSTCHECK_URL` in `/etc/crm/hostcheck.env` |
| backups | The encrypted dump reached the Storage Box | cron `30 2,14 * * *` | 2 hours | `BACKUP_HEARTBEAT_URL` in `/etc/crm/backup.env` |

That is all 20 cron monitors of the plan. Five jobs have a heartbeat in the code but **no external monitor**: `crm ops-status` still shows them as "Försenad".

<!-- heartbeat-without-monitor -->
| Name | Why not |
|:--|:--|
| `webhook_purge` | Clears webhook payloads older than 30 days, daily; a day's delay is harmless. |
| `fortnox_tokens` | Älgamo does not use Fortnox, so the job never has a connection to refresh. |
| `esp_reconcile` | The nightly safety net behind the ESP webhooks (#142). A missed night is caught by the next, which looks back to the last successful run minus a day; each run's result is on the E-posttjänst settings page and in `crm ops-status`. |
| `newsletter_signup_expiry` | Hourly: processes website signups whose job never ran, expires double opt-ins older than 7 days and erases unconfirmed signup contacts after 30 days (#143). Every run catches up on what the last one missed, and nothing in it is urgent within hours. |
| `attachment_sweep` | Deletes stored files whose attachment row is gone, daily. The file is already unreadable from the erasure's commit on, so a late sweep only delays freeing disk space. |
| `imap_sync` | Polls IMAP mailboxes every 10 minutes for sent and reply detection (#126). No organization uses IMAP yet; when one connects a mailbox, give it a monitor (every 10 minutes, grace 10 minutes) by moving a daily purge here. Until then a stalled poll shows on the mailbox card ("Senast synkad") and in `crm ops-status`. |
| `gmail_sync` | Syncs Gmail metadata every 5 minutes for sent and reply detection (#125). Off until `GMAIL_SYNC_ENABLED=true` (the tick still runs and records its heartbeat, doing nothing). When the owner turns Gmail on, give it a monitor (every 5 minutes, grace 10 minutes) by moving a daily purge here. Until then a stalled sync shows on the Gmail card ("Senast synkad") and in `crm ops-status`. |

When a new job gets a heartbeat, add it to one of these two tables (the test fails until it is in one). If it needs a monitor and the plan is full, either move a daily purge to the second table or move to a larger plan.

**Staging**, if it is set up (#104): its own site with the uptime and certificate checks only. Its jobs have no cron monitors; check it with `crm ops-status`.

After saving the env files: `sudo systemctl restart crm-worker`, then `crm ops-status`, and see the monitors turn green in Oh Dear within one schedule.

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
| Every cron monitor in [Set up in Oh Dear](#set-up-in-oh-dear) is green | | |
| A test notification arrives by email and on the phone | | |
| `systemctl stop crm-worker` raises the heartbeat alert within 15 minutes | | |
| `systemctl stop crm-api` raises the host check alert | | |
