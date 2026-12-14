# Documentation

Index of everything under `docs/`. Every new document is linked here (checked by CI once #5 lands).

Hard rules: [hard-rules.md](hard-rules.md). Contributing: [CONTRIBUTING.md](../CONTRIBUTING.md). Local setup: [README.md](../README.md#local-development).

## Overview

- [Hard rules](hard-rules.md): the non-negotiable rules and where each is enforced.
- [Architecture](architecture.md): components, request flow and where each hard rule is enforced.
- [Glossary](glossary.md): Swedish UI terms ↔ English code terms, Swedish formats, adding UI text.
- [UI glossary: Swedish → English](i18n-glossary.md): the terms and style of the English UI catalogue `en.json`, kept in step with `sv.json` by `npm run check-i18n` (#134).

## Development

- [Database](database.md): roles, connections, migrations and schema conventions.
- [Background jobs](background-jobs.md): the arq worker, job conventions (ids only, org-scoped, idempotent, never email), cron and the heartbeat.
- [History and audit](architecture/history-and-audit.md): field-level change history (`record_events`), attaching it to a table, the hard-delete block.
- [Parsing import files in the browser](architecture/import-parsing.md): the Web Worker parser for CSV and Excel, what it returns, encodings, dates, limits and safety (#55).
- [Exports](architecture/export.md): view export (Excel/CSV) and the organization backup (#64).
- [Kunder conventions](architecture/kunder.md): table shape, options, tags, child events, field metadata, per-field conflicts and template seeding for companies, contacts and deals.
- [Newsletter signups](integrations/newsletter-signup.md): the signed endpoint a website's server posts newsletter signups to, the consent checkbox, signing examples in Python and Node, the double opt-in through the ESP and the expiry of unconfirmed signups (#143).
- [Inkommande formulär](integrations/inbound-forms.md): the signed endpoint a website posts form submissions to, signing examples in Python and Node, and how a submission becomes a company, contact, deal, note and reply reminder (#123).
- [Webhooks](integrations/webhooks.md): signed events to an organization's own systems when a company, contact, deal or quote changes; the payload, retries, auto-disable, SSRF rules and verifiers in Python and Node (#137).
- [Claude](integrations/claude-connector.md): the remote MCP connector for Claude Desktop and claude.ai; per-member OAuth (registration, PKCE, hashed rotating tokens), the consent page, the admin switches (connector, changes), the read and write tools and what they never touch (#391).
- [Fortnox](integrations/fortnox.md): Älgamo's own Fortnox, read only and behind a platform-admin flag; the app registration, licences, the OAuth flow, single-use refresh tokens and the daily keep-alive, the read-only client and its rate limit (#129).
- [Leads from OpenOutreach](leads/openoutreach.md): finding leads with OpenOutreach on the member's own machine and loading its CSV through the import wizard; the commands that must never run, and the GDPR notes (#274).
- [Graph change notifications](email/change-notifications.md): subscriptions per mailbox, the two public webhook routes and how a notification becomes a sync (#84).
- [Översikt (dashboard)](architecture/dashboard.md): the filter bar, the KPI tiles, Pipeline per steg and overdue follow-ups per member; how #98 and #99 add widgets (#97).
- [Metric definitions](metrics.md): exactly what Översikt counts: the funnel's cohort, units and steps, Svarsfrekvens, Svar per försök, Mediantid till svar and Per källa (#98).
- [Follow-up engine](architecture/follow-up-engine.md): outreach events, follow-ups, how a sequence runs, and the engine's entry points for mail sync and manual logging (#87).
- [Notifications](architecture/notifications.md): in-app notifications, their producers, the daily job, badges and preferences; never email (#96).
- [Working days and follow-up settings](architecture/working-days-and-follow-up-settings.md): per-organization calendar and follow-up rules, how the engine reads them, and their API (#86).
- [Utseende (the user's font)](architecture/appearance.md): per-user system font stacks under Inställningar → Utseende, how the font is applied without a flash, `PUT /api/me/preferences` and adding a font.
- [Multi-tenancy](architecture/multi-tenancy.md): organizations, memberships, row-level security and the org-scoped table convention ([template](architecture/org-table-template.sql)).
- [Seeding](seeding.md): `crm db-seed`, the seeded organizations and users, adding a seeder, fictional-data rules.
- [Testing](testing.md): unit, integration and end-to-end (Playwright) tests, the per-worker database harness, time and DST.
- [Public REST API](public-api.md): `/api/v1` with organization API keys, key format and storage, read endpoints, pagination, writes with `ETag`/`If-Match` and `Idempotency-Key`, quotes and their status actions, errors, rate limits and versioning (#135, #136).

## Operations

- [Secrets and configuration](secrets.md): settings, where secrets live, the secrets inventory with rotation and blast radius.
- [Logging](logging.md): log format, what may and may not be logged, finding a request id.
- [Operations](operations.md): provisioning the server, deploys and rollback, logs, isolation checks, staging, expiring credentials.
- [Environments: production and staging](ops/environments.md): both instances side by side, the staging rules (never production data, test mailboxes only, never backed up), basic auth, distinct secrets and the smoke test (#104).
- [Runbook: a new organization](runbooks/new-organization.md): creating organizations with `crm org-create` or the platform admin's page, sharing the first owner's link, the DPA acceptance and `crm org-set-gdpr-role` for Älgamo's own organization.
- [Runbook: offboarding an organization](runbooks/offboard-organization.md): `crm org-offboard` (export or waiver, 30 read-only days), cancelling, the nightly purge with its verification, and the certificate of deletion.
- [Runbook: users](runbooks/users.md): becoming platform admin, the Användare page (invite into any organization, reset links, deactivate accounts), org admins' reset links and the user commands.
- [Monitoring](ops/monitoring.md): health endpoint, per-job heartbeats, host check, external EU monitor, and logs without personal data.
- [Isolation from the co-hosted app](ops/isolation.md): every isolation layer (OS user, files, roles, pg_hba, Redis ACL, journal, resource limits, nginx, TLS) with its verification command.
- [nginx and HTTP hardening](ops/nginx.md): TLS, security headers and CSP rollout, CSRF, request limits, redacted logs.
- [Hosting and data locations](hosting.md): where every piece of CRM data lives (R6, EU only).
- [Mailbox connections](email/mail-accounts.md): user-level mailboxes, per-org links, encrypted tokens and the provider interface (#67).
- [Entra app registration for mail](email/entra-app.md): permissions and redirect URIs for connecting Outlook (#69), and the manual check.
- [Admin consent for locked-down tenants](email/admin-consent.md): the guide page, the link and message for IT, the signed state, `mail_tenant_consents` and the approval banner (#71).
- [The CRM never sends email](email/never-send.md): R1 explained, the scopes it requests, drafts instead of sending, and how the rule is enforced in CI and at runtime.
- [Newsletter sending domain](newsletter/sending-domain.md): the separate `news.algamo.se` subdomain, placeholder SPF, DKIM and DMARC records, the DMARC rollout, the Gmail and Yahoo bulk-sender checklist and warm-up (#140).
- [Newsletter sync to the ESP](newsletter/esp-sync.md): connecting an organization's Brevo account, who reaches its lists (audience, segments, payload), one sync step by step, when it runs, and the settings API (#141).
- [ESP webhooks and the nightly reconciliation](newsletter/esp-webhooks.md): registering the webhook, the public endpoint and its checks, what an unsubscribe, bounce, complaint or confirmed signup does, out-of-order events and the 03:30 safety net (#142).
- [Email templates](email/templates.md): variables, the server-side renderer, defaults and the template API (#72).
- [Send detection](email/send-detection.md): the four ways the CRM notices a prepared email was sent, the `sent` outreach event, the status rule, mail sent directly from Outlook, Ångra and the draft lifecycle job (#81).
- [Reply detection](email/reply-detection.md): classifying auto-replies and bounces, when an inbound email is a reply, the Har svarat rule and the bounce chip (#82).
- [Opening an Outlook draft](email/owa-links.md): the pre-opened tab, `webLink` versus the compose deeplink behind `MAIL_OWA_COMPOSE_DEEPLINK`, and the spike that is still to be run (#75).
- [Prepared emails (drafts)](email/drafts.md): Outlook drafts through Graph, the .eml, mailto and copy fallbacks, idempotency and the `email_drafts` table (#74).
- [Email re-matching and history backfill](email/backfill.md): domain events, re-linking stored mail when contacts change, and the per-address backfill with its limits (#79).
- [Synced email on records and who sees it](email/visibility.md): the record timeline, the E-post tab, the three share levels, the most-permissive rule and the single read path (#80).
- [Meetings: read-only calendar sync](email/calendar.md): Anslut kalender with `Calendars.ReadBasic`, what is stored and never stored, Dela med organisationen, meetings on records, the sync job and disconnecting (#127).
- [Gmail mailboxes](email/gmail.md): Anslut Gmail with the read-only `gmail.metadata` scope, the refused-grant check, the 30-day first read and the history sync that feeds send and reply detection; never a body, never sending (#125).
- [IMAP mailboxes](email/imap.md): Anslut via IMAP for other email hosts, the connection test, the encrypted password, drafts appended to the Drafts folder and the headers-only poll that feeds send and reply detection; never SMTP (#126).
- [Entra ID app registration](entra-app-registration.md): Sign in with Microsoft, permissions, redirect URIs, how sign-in and account linking work.
- [Entra admin consent](entra-admin-consent.md): instructions for an IT admin of a strict Microsoft 365 tenant (linked from the login page).
- Sign in with Google and "Öppna i Gmail" (#124): scope policy, account linking, the Google Cloud consent-screen checklist and verification paths are in [ADR 0004](adr/0004-gmail-scopes.md).

## Security

- [Threat model](security/threat-model.md): assets, actors, trust boundaries, threats with mitigations, accepted risks.
- [Entra app permission audit](security/entra-app.md): the permissions configured in the portal, checked every milestone (no `Mail.Send`).
- [Incident response](ops/incident-response.md): contain, investigate, GDPR breach assessment (controller vs processor, 72 h), record. [Template](ops/incident-template.md).
- [GDPR: permanent erasure and contactability](security/gdpr.md): what an erasure removes, the database functions that enforce it, the suppression list, the erasure journal and replay after a restore (#116), and who may be contacted: "Kontakta inte" overrides, `{integritetslänk}` and lifting a suppression (#112).
- [Support access](security/support-access.md): an owner's time-boxed grant for the platform admin, the per-request check, the support actor in history and audit, and why a support session never touches a mailbox (#33).
- [Rate limits](security/rate-limits.md): buckets per user, org and IP prefix, and the checklist of endpoints that must use them.
- [GitHub repository settings](security/github-settings.md): secret scanning, push protection, code scanning, the rules on `main`.
- [Operator hardening checklist](ops/operator-hardening.md): MFA, SSH, tokens, break-glass.

## Legal

Templates in Swedish, not legal advice; a lawyer's review is recommended before paying organizations start using the CRM.

- [Legal documents](legal/README.md): what each document is for, who accepts it, roles (controller vs processor), the rule for new external services, and the onboarding checklist (#113).
- [Personuppgiftsbiträdesavtal](legal/personuppgiftsbitradesavtal.md): the data processing agreement (art. 28) with every organization other than Älgamo's own, and where each procedure is described.
- [Underbiträden](legal/underbitraden.md): the single list of sub-processors, and the external services that are not sub-processors.
- [Integritetsmeddelande, mall](legal/integritetsmeddelande-mall.md) ([English](legal/integritetsmeddelande-mall.en.md)): privacy notice template (art. 13/14) for an organization's contacts, with a B2B-sales and a sponsorship/partnership variant.
- [Behandlingsregister, mall](legal/behandlingsregister-mall.md): record-of-processing template (art. 30), prefilled with the CRM's processing, and Älgamo's processor record.

## Architecture decision records

- [ADR template](adr/0000-template.md)
- [ADR 0001: License](adr/0001-license.md): Apache-2.0.
- [ADR 0002: External uptime and heartbeat monitor](adr/0002-uptime-monitor.md): EU options compared (proposed: Oh Dear).
- [ADR 0003: Newsletter email service](adr/0003-newsletter-esp.md): Brevo and MailerLite compared (proposed: Brevo) (#140).
- [ADR 0004: Gmail scopes, Google sign-in and Gmail drafts](adr/0004-gmail-scopes.md): no Gmail scope that can send; drafts as the Gmail compose window; verification paths and the consent-screen checklist (#124); `gmail.metadata` for the read-only Gmail sync (#125). Accepted 2026-12-14.
- [ADR 0005: The Claude connector](adr/0005-claude-connector.md): a remote MCP server with per-member OAuth; Anthropic as an accepted R6 exception, off by default per organization (#391). Accepted 2026-12-14; amended the same day for write tools behind a second admin switch.
