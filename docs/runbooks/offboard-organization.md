# Runbook: offboarding an organization

When a customer leaves, their organization is deleted completely and they get a certificate of deletion ("Intyg om radering"), as the DPA promises (#118). Only the operator does this, from the CLI on the server. No role in the organization can start it, and there is no route for it.

Code: `src/crm/tenant/offboarding.py`, the database functions in `migrations/0055_org_offboarding.sql`, the job `org_purge` (`src/crm/worker/jobs/org_purge.py`).

Every name and address below is a placeholder (R2).

## 1. Make sure they have their data

Offboarding needs a full organization export ([#64](https://github.com/Adamact/Algamo-CRM/issues/64), audit action `export.backup`) from the last 30 days. Ask an owner to run **Inställningar → Exportera all data** and confirm they have the file. If the customer declines the export in writing, pass `--waiver` with the reason instead. The waiver is recorded in the audit log and the tombstone.

## 2. Start

```sh
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm org-offboard <org-id> \
  --operator "<your name>" [--waiver "<reason>"]
```

In one transaction:

- Every active membership ends, owners included, through the member-offboarding path. Each person's mailbox links to the organization are removed and the credentials nothing else uses are shredded (#70). People left with no organization are signed out everywhere. Audit `member.deactivated` with `reason: org_offboarding`.
- Pending invitations are revoked.
- The organization becomes `offboarding`, and its deletion is scheduled 30 days ahead. Until then it is **read-only**. Every request that would change something gets 409 `org_offboarding` with the date, and the app shows "Organisationen avslutas {datum} och är skrivskyddad." Reading and exporting still work for anyone who still has access.
- A tombstone row is written to `org_offboarding_log`, and audit `org.offboarding_started` records the date, the export or waiver, and the counts.

User accounts are not deleted. A person with another organization keeps it. A person with none keeps a dormant account that the platform admin can deactivate ([users.md](users.md)).

## Cancelling within the 30 days

```sh
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm org-cancel-offboarding <org-id>
```

The organization becomes active again. The memberships the offboarding ended come back with their previous roles (audit `member.reactivated`, `reason: offboarding_cancelled`), and audit `org.offboarding_cancelled` is written. Revoked invitations, mailbox connections and sessions do not come back. Members sign in again, reconnect their mailbox, and owners invite again.

## 3. The purge (automatic)

The daily job `org_purge` (02:50) deletes every organization whose date has passed:

1. It appends `{"kind": "org_purge", "org_id": ..., "purged_at": ...}` to the GDPR journal before anything is deleted ([gdpr.md](../security/gdpr.md#erasure-journal-and-restores)).
2. It empties every organization-scoped table in batches of 1,000 rows. Each batch runs in its own transaction with a 60-second statement timeout. Tables that reference others go first, and history and the audit log go last. The deletes run through `crm_purge_org_batch`, which works only for an organization that is offboarding past its date. That function is the only path around the hard-delete and history guards, and it uses an `org_purge` delete policy that every organization-scoped table has. A test fails if a table is missing it.
3. `crm_purge_org_finish` verifies that no organization-scoped table still holds a row of the organization, then deletes the organization itself.
4. A platform audit row `org.purged` records the old id and the row count. The tombstone records the time and the counts per table.

If the run is interrupted, the next night's run continues where it stopped. Job heartbeat: `org_purge` (24 h).

## 4. The certificate

```sh
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm org-deletion-certificate <org-id> --out /tmp/intyg.html
```

It writes "Intyg om radering" in Swedish from the tombstone: the organization's id, the SHA-256 of its name (the name itself is gone), the dates, the export date or "Ingen (undantag)", and the rows deleted per table. Print it to PDF and send it from your own mail (R1: the CRM sends nothing). Delete the file afterwards.

## What remains

- The tombstone in `org_offboarding_log` holds ids, the name hash, dates, your operator label and counts. It holds no personal data. Nobody in the app can read it.
- Platform audit rows (`org.purged`) and the GDPR journal line.
- Backups. They expire within 30 days plus 7 days of snapshots ([operations.md](../operations.md#backup-och-återställning)). If a backup taken before the purge is restored, `crm gdpr-replay-erasures --since <restore point>` (step 1 of "After any restore") deletes the organization again.
