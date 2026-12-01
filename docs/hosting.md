# Hosting and data locations

Every place where Älgamo CRM stores or processes data, and where it is. Hard rule [R6](hard-rules.md#r6-eu-only): CRM data stays in the EU, and **any new service that stores or processes CRM data gets a row here** (with an EU location) before it is used. This page is input for the record of processing (SEC epic).

| Service | What it holds | Location | Notes |
|:--|:--|:--|:--|
| Hetzner server (Ubuntu, shared with Attestro) | Everything: Postgres (all CRM data), Redis (job queue with ids only), the app, logs (journald, nginx) | EU: Hetzner data center _to be filled in by Adam_ (must be in the EU) | Isolated from Attestro: own OS user, database, roles, Redis keys/ACL user, systemd limits ([operations.md](operations.md)). |
| External uptime and heartbeat monitor (#105) | Nothing from the CRM's data: the health URL, heartbeat pings (URLs and timings) and alerts to Adam | EU: provider and location _to be filled in by Adam_ (must be an EU data location) | Checks `/api/health` and the TLS certificate; dead-man's switches per job and for the host check ([ops/monitoring.md](ops/monitoring.md)). |
| Hetzner Storage Box (#13) | Database dumps twice a day and the GDPR erasure journal, **encrypted with age** before they leave the server (Hetzner cannot read them); dumps are kept 30 days, plus 7 daily Storage Box snapshots (#110) | EU: Hetzner Storage Box location _to be filled in by Adam_ (Falkenstein/Nuremberg DE or Helsinki FI) | SFTP on port 23 with a dedicated key and a **sub-account** limited to `crm/` that cannot delete snapshots; automatic snapshots (daily, keep 7) are enabled in the Hetzner console; the private age key stays offline ([operations.md](operations.md#backup-och-återställning)). |
| GitHub (`Adamact/Algamo-CRM`, public) | Source code, issues, CI runs | US (GitHub) | **Code only, no customer data** (R2): fixtures and seeds are fictional, real exports stay in the gitignored `private/` folder. CI uses fictional data only. |
| Microsoft Entra ID | Sign-in (identity of the user's own Microsoft account/tenant) | The user's own tenant; Älgamo's registration in its EU work tenant | The CRM receives an ID token at sign-in and stores tenant id + object id + the verified email ([entra-app-registration.md](entra-app-registration.md)); no Microsoft tokens are stored for sign-in. The mail epic adds draft-only mailbox access and updates this row. |
| Let's Encrypt | The TLS certificate for `crm.algamo.se` | US (ISRG) | Certificate only: the domain name, no CRM data. |

The CRM sends no email and uses no analytics, CDN or third-party scripts (no web fonts, no external assets: [CONTRIBUTING.md](../CONTRIBUTING.md#stack-and-conventions)).
