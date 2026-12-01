# GDPR: permanent erasure

R4 says nothing is silently hard-deleted: "Ta bort" is a soft delete with restore from Papperskorg. Erasure on request (GDPR art. 17) is the one exception. It really removes the data, it is recorded, and it stays in force through mail syncs, imports and restores from backup (#116). Register extracts (art. 15) are described with the personal-data registry in `src/crm/gdpr/registry.py` (#115).

Code: `src/crm/gdpr/erasure.py` (the cascade), `suppression.py`, `journal.py`, `replay.py`, `email_hash.py`; the database functions are in `migrations/0042_gdpr_erasure.sql`; endpoints in `src/crm/api/gdpr.py`.

## Who and how

Organization owners and admins only (permission `gdpr.erase`). Members cannot erase, and their "Ta bort" is unchanged.

- Contact record → **Radera permanent (GDPR)**, the same command in ⌘K on a contact page, and Inställningar → Integritet → **Begäran om radering** (look the person up by address). Soft-deleted contacts can be erased too.
- The dialog shows counts per category first (`POST /api/o/{org}/gdpr/erasure-preview`), asks for a reason (**Begäran från den registrerade**, **Invändning**, **Gallring**, **Annat**) and an optional note, and is confirmed by typing `RADERA`. **Detta kan inte ångras.**
- `POST /api/o/{org}/gdpr/erasures` `{contact_id, reason, note, confirmation}` answers with the counts and the notes to review. The server checks the typed confirmation too. Rate limited with the `gdpr_erasure` bucket.

## What is removed

One transaction, in the contact's organization only:

| Data | What happens |
|:--|:--|
| The contact, its addresses, tags, custom field values, favorites | Deleted. Contacts merged into it (#62) are the same person and go too |
| Notes and tasks | The links are deleted. A note or task linked to nobody else is deleted. One that is also linked to other records is **kept** and listed as **Anteckningar som kan nämna personen**: free text cannot be searched reliably, so the admin reviews those by hand |
| Deals | Keep their company; the contact link is cleared |
| Synced email | Every message the person took part in (from, to, cc, bcc; by contact link or by address) is deleted whole, with participants and sources. Other messages of the same conversation stay |
| Import staging rows, merge snapshots | Cleared (`erase_import_data_for_record`, `scrub_merge_snapshots_for_record`) |
| History | The values in the history of every deleted row are replaced by `{"redacted": true}`; each deleted row leaves one `erased` event |

Not touched: the member's actual mailbox (copies there are deleted in Outlook by the member; the dialog says so), and free text on other records that happens to mention the person.

Attachments, prepared drafts and follow-up entries have no tables yet. The issue that adds such a table adds it to `ERASABLE_TABLES` in `erasure.py`, to `gdpr_erasable_tables` in a migration, and to the cascade; `tests/integration/test_gdpr_erasure.py` scans every column of every table of the organization for the erased person's name and address, so a forgotten table fails that test once its fixtures are added.

## How the database enforces it

`crm_app` cannot delete tracked rows or change history. The only way is through definer functions owned by `crm_owner`:

- `crm_gdpr_begin_erasure(contact, email_hashes, reason, actor, note, erasure_id)` checks that the contact is in the transaction's organization, writes the `gdpr_erasure_log` row and marks the transaction. One erasure per transaction.
- `crm_gdpr_delete_rows(table, ids)` refuses unless an erasure was begun in this transaction, the table is in `gdpr_erasable_tables` (owner-managed) and every id is a row of this organization. It redacts the rows' history and then deletes each through `crm_hard_delete_for_erasure` (#18): one `erased` event and one `gdpr.record_erased` audit row per row. There is no second delete mechanism.
- `crm_gdpr_finish_erasure(counts)` stores the counts on the log row.

A direct `DELETE` or `UPDATE` on business rows, `record_events`, `gdpr_erasure_log` or `gdpr_suppressions` as `crm_app` still fails.

## What is kept as evidence

No name and no address anywhere:

- `gdpr_erasure_log`: erasure id, contact id, keyed address hashes, time, who, reason, note, counts. The note is the admin's own text; the dialog asks them not to name the person.
- Audit entry `gdpr.erasure` with the erasure id, reason and counts.
- `gdpr_suppressions`: one row per address of the person.

## Suppression list

So that a mail sync or a later import does not bring an erased person back, each of their addresses is stored as a keyed hash: HMAC-SHA256 of the normalized address with a per-organization key derived by HKDF from `GDPR_SUPPRESSION_KEY` and the organization id (`email_hash(settings, org_id, email)`). The same address in two organizations gives unrelated hashes, and an erasure in one organization creates no suppression in another: each organization is its own controller.

`is_suppressed(conn, settings, org_id, email)` in `src/crm/gdpr/suppression.py` is the check. Wiring it into contact creation, imports, mail sync and drafts is #112.

`GDPR_SUPPRESSION_KEY` is required in staging and production: the app refuses to start without it ([secrets.md](../secrets.md)). Rotating it invalidates every stored hash, and the plain addresses no longer exist, so rotation needs a plan (keep the old key and check against both until the list is rebuilt). Do not rotate it casually.

## Erasure journal and restores

A backup taken before an erasure still holds the person, and a database restored from it does not know the erasure happened. So every erasure appends one JSON line to `GDPR_JOURNAL_DIR/YYYY-MM.jsonl` (default `/var/lib/crm/gdpr-journal/`):

```json
{"erasure_id": "...", "org_id": "...", "contact_id": "...", "email_hashes": ["..."], "erased_at": "..."}
```

- The line is written and fsynced **before** the transaction commits. If it cannot be written, the erasure is aborted with nothing deleted (503 `erasure_journal_unavailable`: "Raderingen kunde inte slutföras. Försök igen.").
- If the commit fails after the line was written, the line stays. A later replay then erases the person, which is what the admin asked for.
- The directory must be writable by the app and readable by `crm-backup`. The app creates the files for its own user only (mode 0600), so give the backup user read access with a default ACL, once: `install -d -m 0750 -o crm -g crm /var/lib/crm/gdpr-journal && setfacl -m u:crm-backup:rx,d:u:crm-backup:r /var/lib/crm/gdpr-journal`. Every backup run uploads it, encrypted, to `crm/journal/` on the Storage Box, and never prunes it ([operations.md](../operations.md#backup-och-återställning)).

After any restore, before anyone uses the app:

```bash
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm gdpr-replay-erasures --since 2026-12-01T01:30:00Z
```

For every journal entry at or after the restore point it erases the contact again (by id, and any other contact with one of the entry's address hashes) and re-inserts the suppressions. Each replayed erasure writes `gdpr.erasure_replayed`. Running it twice changes nothing. It exits with 1 when a journal line could not be read.

Backups themselves expire after 30 days plus 7 days of snapshots (#110), so an erased person is gone from every backup within the 40 days the DPA promises.
