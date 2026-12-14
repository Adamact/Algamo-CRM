# Background jobs

Work that does not belong in a request (mailbox sync, follow-up due dates, retention, imports) runs in a separate worker process: [arq](https://arq-docs.helpmanual.io/) on Redis. In production it is `crm-worker.service` (systemd, #12); locally it is `uv run crm worker`.

## Running it

```bash
docker compose up -d          # Postgres and Redis
uv run crm worker             # logs JSON lines; Ctrl+C stops it gracefully
uv run crm enqueue heartbeat  # enqueue a registered job by name (dev/ops helper)
uv run crm enqueue some_org_job --org <uuid> --arg mailbox_id=<uuid> --job-id mail_sync:<uuid>
```

`crm enqueue` refuses unknown job names and invalid arguments (exit code 2) and exits 1 when Redis cannot be reached.

`GET /api/health` reports `worker`:

| Value | Meaning |
|:--|:--|
| `ok` | the heartbeat is younger than 3 minutes |
| `stale` | the heartbeat is older than 3 minutes (the worker stopped or hangs) |
| `unknown` | no heartbeat key, or Redis cannot be reached |

The worker state never changes the HTTP status: the API stays usable while the worker is down.

## Settings

Built by `crm.worker.main.worker_settings()` from `get_settings()`:

| Setting | Value |
|:--|:--|
| Redis | `REDIS_URL`, via `RedisSettings.from_dsn` (ACL user, password and DB number are honoured) |
| Queue | `crm:queue` |
| Concurrency | `max_jobs = 5` |
| Timeout | `job_timeout = 300` s (a job can lower it with `@job(timeout_seconds=...)`) |
| Retries | `max_tries = 5`, exponential backoff 10 s, 20 s, 40 s, 80 s (capped at 10 min) |
| Results | kept for `keep_result = 3600` s; a job declared `@job(repeatable=True)` stores none |
| Cron time zone | `Europe/Stockholm` |
| Shutdown | on SIGTERM (Ctrl+C on Windows) the worker stops picking jobs, waits up to 30 s for running jobs, then cancels the rest, which arq puts back on the queue |

On startup the worker opens the psycopg pool and runs the same role guard as the API: it **refuses to start** with a superuser or `BYPASSRLS` database role.

## Redis keys

Every key the CRM writes starts with `crm:`, because the Redis server is shared with other apps. arq hardcodes `arq:` prefixes; `crm.worker.keys.apply_key_prefix()` rewrites them to `crm:arq:` when `crm.worker` is imported. A unit test fails if an arq upgrade adds a prefix the patch misses, and an integration test scans Redis for keys outside `crm:`.

| Key | What |
|:--|:--|
| `crm:queue` | the job queue (sorted set) |
| `crm:arq:job:<id>`, `crm:arq:result:<id>`, `crm:arq:in-progress:<id>`, `crm:arq:retry:<id>` | arq's per-job keys |
| `crm:worker:heartbeat` | Unix time of the last heartbeat (TTL 10 min) |

## Adding a job

1. Create a module in `src/crm/worker/jobs/`, e.g. `mail_sync.py`:

   ```python
   from arq.cron import cron

   from crm.worker.job import JobContext, job


   @job(org_scoped=True)
   async def mail_sync(ctx: JobContext, *, org_id: str, mailbox_id: str) -> None: ...


   functions = [mail_sync]
   cron_jobs = []  # optional: cron(fn, name="cron:...", minute=..., ...)
   ```

2. Append the module to `JOB_MODULES` in `src/crm/worker/jobs/__init__.py`. `main.py` and `crm enqueue` read only that registry.
3. Enqueue it from an endpoint:

   ```python
   queue: Annotated[JobQueue, Depends(get_queue)]
   await queue.enqueue("mail_sync", org_id=org.id, mailbox_id=box.id, _job_id=f"mail_sync:{box.id}")
   ```

`@job()` sets the `job`, `job_id` and (for org-scoped jobs) `org_id` log context, and turns any exception into a retry with backoff until `max_tries` is reached. `JobArgumentError` is never retried.

## Conventions

- **Ids only in job arguments.** Arguments are uuids, ints, bools or short strings, never names, email addresses or message bodies, so Redis never holds personal data. `JobQueue.enqueue` rejects other types and strings containing `@`; the job loads what it needs from the database.
- **Org-scoped jobs take `org_id`** and do their work inside the org-scoped transaction helper (#16), exactly like a request (R3). A job never works "across all orgs" in one transaction: a "for each org" cron job enqueues one job per organization instead.
- **Idempotent by design.** A job can run twice (retries, redelivery after a crash), so use upserts, "already done" checks and `_job_id` deduplication (`mail_sync:<mailbox_id>`): a second enqueue with the same `_job_id` is ignored while the first is queued, running or its result is kept. Results are kept for an hour, so a job that is enqueued again under one fixed id (a mailbox sync every five minutes, a button a member can press twice) must be declared `@job(repeatable=True)`: it stores no result and its id is free as soon as the run ends. Without it every enqueue in the following hour is dropped silently (#348). An id that already differs per run (a batch id, a minute, a submission id) needs nothing.
- **History and audit** for mutations made by jobs use the actor "System (bakgrundsjobb)" (#18).
- **Jobs never send email** (R1, R8). A follow-up job prepares queue items and drafts; a human presses Send.
- **Time** comes from `crm.core.clock`, so tests can freeze it. Business-day logic (Swedish holidays) belongs in the job, not in cron expressions.

## Built-in jobs

| Job | Schedule | What |
|:--|:--|:--|
| `heartbeat` | every minute, and at startup | sets `crm:worker:heartbeat`; job heartbeat `heartbeat` (interval 1 min): `job_heartbeats` and the external ping (#105) |
| `cleanup_auth` | hourly at :17 | deletes expired `oauth_states` (Microsoft and Google sign-in alike, #124), `auth_login_failures` older than 24 h, `auth_login_locks` untouched for 24 h (#107) and `user_sessions` that expired more than 30 days ago; tables that do not exist yet are skipped. The Claude connector (#391): authorization requests past their 10 minutes, and through `crm_purge_mcp()` codes and tokens that expired more than a day ago and client registrations unused for a week; grants with no usable refresh token left are revoked (`expired`) in their organization. The app role has no `DELETE` on `user_sessions` (#8), so sessions go through `purge_expired_sessions()` (migration 0003), a `SECURITY DEFINER` function that never deletes a session that expired less than 30 days ago |
| `import_retention` | daily at 03:15 | import staging (#54): `draft`/`planned` batches idle for 7 days get their rows deleted and status `expired`; committed batches past `undo_expires_at` (commit + 30 days) get their staged values cleared and `data_purged_at` set. Organizations come from `crm_import_retention_orgs()` (a `SECURITY DEFINER` function returning ids only), then one `system_tx` each; every purge writes `import.staging_purged`. Job heartbeat `import_retention` (interval 24 h) |
| `inbound_purge` | daily at 03:40 | Inkommande formulär (#123, [inbound-forms.md](integrations/inbound-forms.md)): clears the payload of website form submissions older than 90 days. Organizations come from `crm_inbound_purge_orgs()` (ids only), then one `system_tx` each; each organization's run writes `inbound.payloads_purged`. `process_inbound_submission` (org-scoped, enqueued by the public endpoint and by "Försök igen") turns one submission into a lead as the integration actor "Webbformulär: <namn>" and never sends anything. Job heartbeat `inbound_purge` (interval 24 h) |
| `webhook_dispatch` | every minute | Utgående webhooks (#137, [webhooks.md](integrations/webhooks.md)): posts due deliveries. Organizations come from `crm_webhook_due_orgs()` (ids only); per organization up to 50 rows are claimed with `FOR UPDATE SKIP LOCKED` and a 5-minute lease, posted outside any transaction (10 s timeout, SSRF check again, no redirects) and recorded in a `system_tx`. Retries after 1 min, 5 min, 30 min, 2 h, 6 h, 12 h and 24 h, then `dead`; 20 failures in a row turn the endpoint off (`webhook.auto_disabled`, in-app notice to owners and admins). `dispatch_webhooks_for_org` (org-scoped) does the same for one organization, enqueued by "Skicka testhändelse" and "Försök igen". Job heartbeat `webhook_dispatch` (interval 5 min) |
| `outreach_batch` | enqueued | Utskick (#144): one batch's Outlook drafts, one at a time in the member's mailbox (folder "CRM-utskick"), at least `OUTREACH_PACE_SECONDS` apart. One batch per mailbox at a time (session advisory lock). Graph throttling: `Retry-After` honoured, exponential backoff with jitter, 5 attempts per item. A mailbox that needs reconnecting ends the batch (`needs_reauth`). Idempotent through each item's pre-generated draft id. Enqueued by "Skapa {n} utkast" and "Försök igen" with a fresh job id; never sends (R1) |
| `outreach_batch_resume` | every 5 minutes | Enqueues `outreach_batch` for batches queued or running without progress for 5 minutes (a dead worker, a queue that was down at the start, a batch that waited for another in the same mailbox). Work list from `crm_outreach_stalled_batches()` (ids only). Job heartbeat `outreach_batch_resume` (interval 5 min) |
| `attachment_sweep` | daily at 04:20 | Deletes stored files in `CRM_FILES_DIR` whose `attachments` row is gone (a GDPR erasure, an offboarded organization's purge, an upload that rolled back) and stale temporary files, once they are an hour old. Organizations come from the directory names, one `system_tx` each (ids only). The file of an erased row is unreadable from the erasure on (its key was in the row); this removes the ciphertext. Job heartbeat `attachment_sweep` (interval 24 h) (#122) |
| `webhook_purge` | daily at 03:50 | Clears webhook delivery payloads and answers older than 30 days. Organizations come from `crm_webhook_purge_orgs()` (ids only), one `system_tx` each, audited as `webhook.deliveries_purged`. Job heartbeat `webhook_purge` (interval 24 h) |
| `mail_draft_lifecycle` | daily at 04:10 | drafts nobody sent (#81, [send-detection.md](email/send-detection.md)): `deleted` 14 days after the provider answered 404, `abandoned` after 30 days, `unknown` when the mailbox is no longer connected. Statuses only, one `system_tx` per organization |
| `retention_scan` | daily at 03:30 | retention review, "Gallring" (#117): flags contacts with no activity for the organization's retention period, one `UPDATE` per organization in its own `system_tx` (organizations from `crm_retention_scan_orgs()`, ids only). It flags and never deletes ([gdpr.md](security/gdpr.md#retention-review-gallring)). Job heartbeat `retention_scan` (interval 24 h) |
| `org_purge` | daily at 02:50 | offboarding (#118): deletes every organization whose 30 read-only days have passed (`crm_org_purge_due()`, ids only). A journal line first, then batches of 1,000 rows per table through `crm_purge_org_batch` (each its own transaction, 60 s statement timeout), and `crm_purge_org_finish` verifies zero rows before the organization row goes. Resumes where an interrupted run stopped. Nothing is sent. Job heartbeat `org_purge` (interval 24 h) ([runbook](runbooks/offboard-organization.md)) |
| `api_housekeeping` | daily at 04:25 | public API (#136): deletes idempotency keys older than 24 hours. Organizations come from `crm_api_idempotency_purge_orgs()` (ids only), then one `system_tx` each. `api_idempotency_purge` with an `org_id` is the same for one organization. Job heartbeat `api_housekeeping` (interval 24 h) |
| `esp_sync` | every minute at :40 s | newsletter sync (#141, [esp-sync.md](newsletter/esp-sync.md)): for each organization from `crm_esp_sync_due_orgs()` (ids only; due every 15 minutes, at once after an opt-out, suppression, erasure, segment change or "Synka nu", with backoff after errors), `sync_org` under a per-organization advisory lock: deletes erased contacts in the ESP, removes addresses no longer allowed from every list, upserts the audience and segments with a final suppression check, then records counts. Stops starting new organizations after 40 s. `esp_sync_org` (org-scoped) is the same for one organization, enqueued by "Synka nu". It never sends (R1). Job heartbeat `esp_sync` (interval 1 min) |
| `esp_webhook_process` | enqueued | ESP webhooks (#142, [esp-webhooks.md](newsletter/esp-webhooks.md)): applies one stored webhook event as the system (unsubscribe, hard bounce, complaint: withdraw and suppress; list addition: confirm the pending double opt-in after reading the contact in the ESP again). Ids only: the event row holds the address encrypted until it is processed, then wipes it. A repeated job changes nothing. Enqueued by `POST /api/webhooks/esp/{connection_id}` with the job id `esp_webhook_process:<event>` |
| `newsletter_signup_process` | enqueued | Website newsletter signups (#143, [newsletter-signup.md](integrations/newsletter-signup.md)): as the system ("Anmälan till nyhetsbrevet"), finds the contact by any of their addresses or creates one (`data_source='web_form'`, `legal_basis='consent'`, no pipeline), records the `pending` consent and asks the ESP to send its double-opt-in confirmation. Already-confirmed addresses change nothing. Ids only: the signup row holds the payload encrypted until it is processed, then wipes it. An ESP that is down is retried (3 attempts), then the signup is `failed`. Enqueued by `POST /api/public/newsletter/signup/{endpoint_id}` with the job id `newsletter_signup_process:<signup>` |
| `newsletter_signup_expiry` | hourly at :17 | Unconfirmed signups (#143): for each organization from `crm_newsletter_signup_expiry_orgs()` (ids only), processes signups whose job never ran, expires `pending` double opt-ins older than 7 days, and erases a contact an unconfirmed signup created 30 days on, if nobody worked with it, through the erasure cascade with the reason `unconfirmed_signup_purge` (audited as `gdpr.erasure` and `newsletter.unconfirmed_signup_purged`; no suppression). One organization's failure never stops the others. Job heartbeat `newsletter_signup_expiry` (interval 1 h) |
| `esp_reconcile` | daily at 03:30 | ESP webhooks' safety net (#142): for each organization from `crm_esp_nightly_orgs()` (ids only), suppresses the addresses the ESP reports as unsubscribed or blocklisted since the last run minus a day that the CRM missed (`esp.reconcile_completed`), applies events whose job never ran, then deletes webhook events 180 days after processing (`esp.webhook_events_purged`). One organization's failure never stops the others. Job heartbeat `esp_reconcile` (interval 24 h) |
| `consent_ip_purge` | daily at 03:45 | newsletter consent (#138): clears the IP address and user agent of consents withdrawn or expired more than 24 months ago. Organizations come from `crm_consent_ip_purge_orgs()` (ids only), then one `system_tx` each; a purge writes `newsletter.consent_ip_purged` with the count ([gdpr.md](security/gdpr.md#newsletter-consent-and-the-marketing-suppression-list)). `consent_ip_purge` with an `org_id` is the same for one organization. Job heartbeat `consent_ip_purge` (interval 24 h) |
| `membership_expiry_sweep` | hourly at :07 | membership end dates (#32): for every organization (ids from `crm_membership_expiry_orgs()`), one `system_tx` that deactivates the active memberships whose `access_until` is before the organization's local date, as the system, with the deactivation hooks and audit `member.deactivated` (`reason: access_until`). Never the last active owner. `membership_expiry` is the same for one organization (`--org`). Job heartbeat `membership_expiry` (interval 60 min) |
| `support_access_expiry` | every 5 minutes (:01, :06, …) | support access (#33, [support-access.md](security/support-access.md)): writes `support.expired` once for each grant that ran out without being revoked and sets `expired_logged_at`. Access itself already ended at `expires_at` (the grant is re-checked per request). Organizations come from `crm_support_expiry_orgs(now)` (ids only), then one `system_tx` each. Job heartbeat `support_access_expiry` (interval 5 min) |
| `fortnox_tokens` | daily at 04:17 | Fortnox (#129, [fortnox.md](integrations/fortnox.md)): refreshes every active Fortnox connection under its row lock, so the 45-day single-use refresh token never runs out unused; a refused refresh sets `auth_failed` and writes `fortnox.refresh_failed`. Skips when `FORTNOX_CLIENT_ID`/`FORTNOX_CLIENT_SECRET` are unset. Organizations come from `crm_integration_connection_orgs('fortnox')` (ids only), then one `system_tx` each. Job heartbeat `fortnox_tokens` (interval 1 day) |
| `compute_follow_up_due_sweep` | every 10 minutes (:03, :13, …) | follow-ups (#88): for every organization (ids from `crm_follow_up_job_orgs()`), one `system_tx` under a per-organization advisory lock that (1) applies outreach events the engine has not applied yet (at most 500 per run; the safety net for a mailbox sync whose call to the engine failed) and (2) recomputes the due dates of follow-ups flagged by "Ja, räkna om" after a calendar or rule change, with one `follow_up.recomputed` audit entry per batch. `compute_follow_up_due` is the same for one organization and is enqueued on demand with the job id `follow-ups-due:<org>`. It never sends anything (R8). Job heartbeat `followup_due` (interval 10 min) |
| `generate_daily_notifications` | every 15 minutes (:01, :16, …) | notifications (#96): for every organization (ids from `crm_follow_up_job_orgs()`), one `system_tx` that, from 07:00 local time on a working day of the organization's calendar, makes each active member's `task_due`, `final_review_due` and `daily_summary` notifications. Dedupe keys with the local date make every later run that day a no-op. `generate_daily_notifications_for_org` is the same for one organization. In-app only: nothing is sent (R1). Job heartbeat `daily_notifications` (interval 15 min) |
| `quote_expiry_sweep` | daily at 06:00 | offerter (#121): for every organization (ids from `crm_follow_up_job_orgs()`), one `system_tx` that (1) sets sent quotes whose "Giltig till" has passed (organization's local date) to `expired` as the system, with audit `quote.status_changed` (`action: expire`), and (2) creates one `quote_expiry` follow-up ("Följ upp idag", owner: the quote's, else the deal's, else the longest-standing admin) for each sent quote whose reminder date has come: `expiry_reminder_working_days` (the `quotes` settings section, default 3) working days of the organization's calendar before "Giltig till". At most one per quote and date; a reminder whose quote no longer awaits an answer is cancelled (`quote_closed`). Idempotent: a second run changes nothing. It never sends anything (R1). `quote_expiry` is the same for one organization (`--org`). Job heartbeat `quote_expiry` (interval 24 h) |
| `calendar_sync_tick` | every 15 minutes (:04, :19, :34, :49) | Möten (#127): asks `crm_calendar_due_mailboxes()` (ids only) for mailboxes with the calendar on, not locked, not throttled and not read in 10 minutes, and enqueues `calendar_sync_mailbox` (job id `calendar-sync:<mailbox>`, at most two at once), which reads calendarView delta read-only and stores each organization's share. Job heartbeat `calendar_sync` (interval 45 min). See [email/calendar.md](email/calendar.md) |
| `imap_sync_tick` | every 10 minutes (:00:40, :10:40, …) | IMAP mailboxes (#126): asks `crm_imap_due_mailboxes()` (ids only, oldest poll first) for active IMAP mailboxes with a syncing link whose folders are not all backing off, and enqueues `imap_sync_mailbox` (job id `imap-sync:<mailbox>`, at most three at once), which takes the mailbox's Redis lock, reads the inbox's and Sent folder's new **headers only** over IMAP and feeds send and reply detection. "Synka nu" enqueues the same job. Never sends; no SMTP. Job heartbeat `imap_sync` (interval 10 min). See [email/imap.md](email/imap.md) |
| `gmail_sync_tick` | every 5 minutes (:02:20, :07:20, …) | Gmail mailboxes (#125), only with `GMAIL_SYNC_ENABLED`: asks `crm_gmail_due_mailboxes()` (ids only, oldest sync first) for active Google mailboxes with a syncing link whose backoff has passed, and enqueues `gmail_sync_mailbox` (job id `gmail-sync:<mailbox>`, at most three at once), which takes the mailbox lease, reads Gmail's history (or the last 30 days of Skickat and Inkorgen the first time) with the read-only `gmail.metadata` scope and feeds send and reply detection. "Synka nu" enqueues the same job. Never sends; no body is read. Job heartbeat `gmail_sync` (interval 5 min). See [email/gmail.md](email/gmail.md) |
| `mail_subscriptions_tick` | hourly at :10 | Graph change notifications (#84): asks `crm_mail_subscription_work()` (ids only) for mailboxes without a subscription for the inbox or sent items, with one expiring within 48 hours, a failed one, or a synced folder without one, and enqueues `mail_subscribe_mailbox` (job id `mail-subscribe:<mailbox>`), which creates, renews or replaces them. Does nothing unless `APP_BASE_URL` is https. Job heartbeat `mail_subscriptions` (interval 60 min). See [email/change-notifications.md](email/change-notifications.md) |

Scheduled jobs register a heartbeat with `@job_heartbeat(name, expected_interval_minutes=...)` (`src/crm/worker/heartbeat.py`, #105): each run is recorded in `job_heartbeats` (`crm ops-status` shows it) and a success pings the job's URL in `HEARTBEAT_URLS`. Expected: `mail_sync` (15 min) and `token_refresh` (MAIL), `followup_due` (FUP), `retention_scan` (#117), `membership_expiry` (#32), `org_purge` (#118), `daily_notifications` (#96), `quote_expiry` (#121), `consent_ip_purge` (#138), `esp_sync` (#141), `esp_reconcile` (#142), `newsletter_signup_expiry` (#143), `api_housekeeping` (#136), `calendar_sync` (#127), `imap_sync` (#126), `gmail_sync` (#125). See [ops/monitoring.md](ops/monitoring.md).

## Tests

Integration tests (`tests/integration/test_worker.py`) run a real worker in burst mode against the Redis from docker compose (CI: the `redis` service). Each test uses its own queue name and keys under `crm:test:<random>:`, so parallel runs never see each other's jobs.
