# ADR 0002: External uptime and heartbeat monitor

- **Status:** Accepted: Oh Dear, chosen by the owner on 2026-12-13
- **Date:** 2026-12-10
- **Issue:** #261

## Context

#105 built the CRM's side of monitoring ([ops/monitoring.md](../ops/monitoring.md)): `/api/health`, the `heartbeat` cron job, `@job_heartbeat` on the scheduled jobs, the host check and the backup ping. What is still missing is the external service that checks the app from outside and alerts the operator when a ping stays away. The CRM never sends alert email itself (R1).

What the monitor receives: the health URL, the heartbeat URLs and the times of the pings, and the operator's alert contact. It receives no CRM data, so it is not a sub-processor ([legal/underbitraden.md](../legal/underbitraden.md)). The operator still wants it in the EU with a DPA, for the alert contacts and because a monitor that leaves the EU would be a step away from R6 ([hard-rules.md](../hard-rules.md#r6-eu-only)).

**Requirements**

1. A company and data storage in the EU, and a DPA. Sub-processors outside the EEA are a minus.
2. HTTP checks of `https://crm.algamo.se/api/health` every 3 minutes or less, from at least 2 locations, alerting only after a confirmed failure (2 consecutive failures or a second location).
3. TLS certificate expiry alerts 14 days ahead.
4. About 10 heartbeat (dead-man's switch) checks with a period and a grace time each: `heartbeat`, `mail_sync`, `token_refresh`, `followup_due`, `retention_scan`, `membership_expiry`, the host check and the backups, plus room for more jobs and staging.
5. Alerts by email and by phone (push or SMS). Maintenance windows or pausing.
6. A price that fits a one-person operator.

All facts below were checked on the vendors' own sites on **2026-12-10**. Prices exclude VAT and change: check them again before buying.

## Options considered

### 1. Oh Dear (Immutable VOF, Belgium)

- **EU and DPA:** a Belgian company, and the DPA is under Belgian law. It is part of the terms, with EU SCCs for transfers outside the EEA and 30 days to object to a new sub-processor ([DPA](https://ohdear.app/data-processing-agreement)). The primary data storage is in Belgium (Combell). The [sub-processors](https://ohdear.app/subprocessors) also include AWS "Global" (check probes, backups and check reports; the region is not stated), Cloudflare (notifications) and US services for billing and the vendor's own tooling (Stripe, GitHub, Laravel Forge, Slack).
- **HTTP:** a check every minute from a primary location. A failure is verified at once from a secondary location, and downtime counts only if both fail. Alerts can wait for a configured number of consecutive failures. European locations include Frankfurt, Paris, London and Stockholm ([uptime monitoring](https://ohdear.app/docs/features/uptime-monitoring)).
- **TLS:** warns daily from 14 days before expiry by default (7 for Let's Encrypt). The threshold is set per monitor, from 1 to 200 days ([certificate health](https://ohdear.app/docs/features/certificate-health-monitoring)).
- **Heartbeats:** "cron job monitoring" gives each job a unique URL, a schedule (frequency or cron expression with a time zone) and a grace time. There are 10 jobs per site in the subscription, pooled across sites ([cron job monitoring](https://ohdear.app/docs/features/cron-job-monitoring)).
- **Alerts:** email, plus phone push through [ntfy](https://ohdear.app/docs/notifications/ntfy), Pushover or Telegram, and Slack and webhooks ([notifications](https://ohdear.app/docs/notifications/notifications)). SMS needs your own Vonage or Twilio account ([SMS](https://ohdear.app/docs/notifications/sms)). There are one-off and recurring [maintenance windows](https://ohdear.app/docs/general/maintenance-windows).
- **Price:** Solo is €15/month for 2 sites, which is 20 cron jobs: enough for production and later staging. There is no free plan, only a 10-day trial ([pricing](https://ohdear.app/pricing)).

### 2. Better Stack Uptime (Better Stack, Inc., USA)

- **EU and DPA:** the contracting company is a Delaware corporation, under New York law ([terms](https://betterstack.com/terms)). Data is stored in EU regions by default ([security](https://betterstack.com/security)). However, the [DPA](https://betterstack.com/dpa) allows transfers to the US (EU–US Data Privacy Framework, then SCCs), and [AWS Inc. (US)](https://betterstack.com/dpa/schedules) is an infrastructure sub-processor.
- **HTTP:** every 3 minutes on the free plan, down to 30 seconds on paid plans ([check frequency](https://betterstack.com/docs/uptime/check-frequency/)). Each monitor is checked from at least 4 locations, and an incident needs failures from at least 3 ([locations](https://betterstack.com/docs/uptime/locations-and-regions/)).
- **TLS:** configurable expiry alerts. The available day options are not listed ([SSL checks](https://betterstack.com/docs/uptime/ssl-certificate-checks/)).
- **Heartbeats:** a unique URL with an expected period and a grace period ([heartbeats](https://betterstack.com/docs/uptime/cron-and-heartbeat-monitor/)).
- **Alerts:** email and Slack on the free plan. Phone calls and SMS need a paid Responder licence. There are mobile apps, maintenance windows and pausing ([pricing](https://betterstack.com/pricing)).
- **Price:** the free plan covers 10 monitors and heartbeats with 3-minute checks ([getting started](https://betterstack.com/docs/uptime/monitoring-start/)). Whether that is one pool of 10 or 10 of each is unclear. Phone and SMS cost about $29/month billed yearly.

### 3. UptimeRobot (UptimeRobot s. r. o., Slovakia)

- **EU and DPA:** a Slovak company, with the DPA part of the terms (SCCs). The DPA names the EU as the primary location and the **United States as the secondary**, with US hosting and SMS/push sub-processors ([DPA](https://uptimerobot.com/dpa/)).
- **HTTP:** every 5 minutes on the free plan and every minute on paid plans. A failure is confirmed by re-checks from other data centres in the region, and multi-region checks are paid only ([locations](https://help.uptimerobot.com/en/articles/11358522-understanding-uptimerobot-locations-and-multi-location-feature)).
- **TLS:** reminders at 30, 14, 7 and 0 days, on paid plans only ([SSL](https://help.uptimerobot.com/en/articles/11358746-monitor-ssl-certificate-expiration-errors-with-uptimerobot)).
- **Heartbeats:** a unique URL, with intervals from 1 minute to 31 days and a grace period. Paid plans only ([cron monitoring](https://uptimerobot.com/cron-job-monitoring/)).
- **Alerts and price:** email, a mobile app, and SMS/voice credits that do not renew. Maintenance windows are paid only. Twelve monitors need Solo (50 monitors), at €19/month yearly or €22/month monthly ([pricing](https://uptimerobot.com/pricing/)).

### 4. Healthchecks.io (SIA Monkey See Monkey Do, Latvia), with a second service for HTTP

- **EU and DPA:** a Latvian company, with data on Hetzner servers in Germany. Some processors are outside the EEA, and it **does not sign DPAs with customers** ([FAQ](https://healthchecks.io/faq/), [privacy](https://healthchecks.io/privacy/)).
- **Heartbeats only:** a period, a grace time or a cron expression per check ([configuring checks](https://healthchecks.io/docs/configuring_checks/)). It has **no HTTP checks and no TLS expiry check** ([docs](https://healthchecks.io/docs/)), so a second service would be needed for those.
- **Alerts and price:** email, SMS, phone calls, Signal, ntfy and Pushover. The free plan covers 20 checks, and Business is $20/month with SMS and phone credits ([pricing](https://healthchecks.io/pricing/)).

### 5. Checkly (Checkly Inc., USA)

- **EU and DPA:** the contracting company is in Boston, under New York law ([terms](https://www.checklyhq.com/terms/)). Data is stored in AWS eu-west-1, but check results may be stored where a check ran, with a fallback to us-east-1 ([security](https://www.checklyhq.com/security/)). The terms refer to a DPA, but neither its text nor a sub-processor list was found.
- **Features:** heartbeats with a period and grace time, HTTP checks from up to 3 locations, alerts after N consecutive failures, and TLS alerts up to 30 days ahead. The free plan has 10 monitors, which is not enough. Maintenance windows and phone calls need the $64/month Team plan ([pricing](https://www.checklyhq.com/pricing/)).

### 6. Self-hosted Uptime Kuma on a second small server

[Uptime Kuma](https://github.com/louislam/uptime-kuma) (MIT) does HTTP and push (heartbeat) monitors and TLS expiry, and has many notification channels. It costs only a small EU VM, but the operator then has to keep that server patched, monitored and backed up, and must make sure its alerts arrive. It also cannot run on the CRM's own server, because a monitor there goes down with the thing it watches.

[Hyperping](https://hyperping.com/subprocessors) (France) was also looked at. It is similar to the others, but stores check data in AWS "primary EU and US regions" and has a 5-minute free plan, so it is not clearly better.

## Comparison

| | Oh Dear | Better Stack | UptimeRobot | Healthchecks.io | Checkly |
|:--|:--|:--|:--|:--|:--|
| Contracting company | Belgium | USA | Slovakia | Latvia | USA |
| Data | EU (Belgium), AWS global for probes and reports | EU by default, US transfers allowed | EU primary, **US secondary** | EU (Germany) | EU, US fallback |
| DPA | Yes, in the terms | Yes | Yes, in the terms | **No** | Referenced, not found |
| HTTP ≤ 3 min, 2+ locations | Yes (1 min, verified from a 2nd location) | Yes | Paid only | **No HTTP checks** | Yes |
| TLS 14 days | Yes | Yes (options not listed) | Paid only | **No** | Yes (≤ 30 days) |
| ~10 heartbeats | Yes (20 on Solo) | Yes (free limit unclear) | Paid only | Yes | Counts toward 10 free monitors |
| Phone alert | Push via ntfy, Pushover or Telegram; SMS needs own Vonage/Twilio | App push; SMS/phone paid | App push; SMS credits | SMS, phone, push | SMS on Starter; phone on Team |
| Maintenance windows | Yes | Yes | Paid only | Pause only | Team plan only |
| Price for this setup | €15/month | $0 (email/Slack) to about $29/month | €19–22/month | $0–20/month plus an HTTP service | $24–64/month |

## Decision

**Recommended: Oh Dear (Solo, €15/month).** It is the only option where the contracting company, the DPA and the primary data storage are all in the EU and that covers every requirement in one service. That means 1-minute checks verified from a second location, 14-day TLS warnings, cron monitors with grace times, maintenance windows and phone push through ntfy. Two things to weigh:

- Check probes, backups and check reports run on AWS with the region not stated, and Cloudflare sends notifications. Only URLs, timings and the operator's contact go there.
- SMS would need a separate Vonage or Twilio account, so phone alerts are push through the ntfy or Pushover app.

**Runner-up: Better Stack** if a free plan matters more than the EU-only contract. It has a US contracting company and allows US transfers in its DPA.

**Chosen (owner, 2026-12-13): Oh Dear.** The checks to create are listed in [ops/monitoring.md](../ops/monitoring.md#set-up-in-oh-dear). The Solo plan's 20 cron monitors cover 18 job heartbeats, the host check and the backups; the remaining job heartbeats are watched with `crm ops-status` only.

## Consequences

Step 2 for the owner, with the chosen service:

1. Create the HTTP check for `https://crm.algamo.se/api/health` (and staging later), with confirmation before alerting, plus the 14-day certificate warning.
2. Create one heartbeat per job in [ops/monitoring.md](../ops/monitoring.md), with a period and grace time as listed there. Put the URLs in `HEARTBEAT_URLS` (`/etc/crm/crm.env`), `HOSTCHECK_URL` (`/etc/crm/hostcheck.env`) and `BACKUP_HEARTBEAT_URL` (`/etc/crm/backup.env`), and in the offline copy ([secrets.md](../secrets.md#inventory)).
3. Set up the phone alert channel and test it. Turn on MFA for the monitor account ([ops/operator-hardening.md](../ops/operator-hardening.md)).
4. Fill in the provider and its EU location in [hosting.md](../hosting.md) and in the "not sub-processors" table in [legal/underbitraden.md](../legal/underbitraden.md).
5. Run the manual checks in [ops/monitoring.md](../ops/monitoring.md) and record the dates.

Revisit this if the vendor's data locations or DPA change, or when the number of jobs outgrows the plan.
