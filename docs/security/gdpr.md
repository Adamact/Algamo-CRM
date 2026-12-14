# GDPR: permanent erasure and contactability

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
| Synced meetings (#127) | The contact's participant rows; a meeting with no other external participant is deleted whole |
| Synced email | Every message the person took part in (from, to, cc, bcc; by contact link or by address) is deleted whole, with participants and sources. Other messages of the same conversation stay |
| Import staging rows, merge snapshots | Cleared (`erase_import_data_for_record`, `scrub_merge_snapshots_for_record`) |
| History | The values in the history of every deleted row are replaced by `{"redacted": true}`; each deleted row leaves one `erased` event |

Not touched: the member's actual mailbox (copies there are deleted in Outlook by the member; the dialog says so), and free text on other records that happens to mention the person.

Prepared drafts (#74, `email_drafts`) for the contact, and drafts with one of their addresses as a recipient, are deleted too, and so are the contact's follow-ups and outreach events (#87, `follow_ups`, `outreach_events`). Attachments have no table yet. The issue that adds such a table adds it to `ERASABLE_TABLES` in `erasure.py`, to `gdpr_erasable_tables` in a migration, and to the cascade; `tests/integration/test_gdpr_erasure.py` scans every column of every table of the organization for the erased person's name and address, so a forgotten table fails that test once its fixtures are added.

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

`is_suppressed(conn, settings, org_id, email)` in `src/crm/gdpr/suppression.py` is the check (`suppressed_among` for many addresses in one query). It is enforced in:

- **mail sync:** a message with any suppressed participant is not stored for that organization (`crm.mail.ingest.ingestor`);
- **contact creation and e-mail changes**, by hand or through quick-add: 409 `email_suppressed` with the refused address in `details.email` (`crm.kunder.people._email_free`). An organization admin (`gdpr.erase`) can lift the suppression with a required reason, e.g. "Personen har själv bett om att bli kund", and save again: `POST /privacy/suppressions/remove` removes the row through the security-definer `crm_remove_gdpr_suppression` (crm_app has no DELETE on the table) and writes `gdpr.suppression_removed` with the keyed hash and the reason, never the address. Members get 403 (#112);
- **drafts:** 409 `email_suppressed`, with no override.

Imports must call it at commit when they are built (#60, #112): a suppressed row is skipped with "Raden hoppades över: adressen är spärrad efter en radering".

## Contactability (#112)

`crm.privacy.contactability` answers "may we reach out to this contact?":

- `can_contact(conn, settings, org_id, contact_id)` returns `ContactCheck(ok, reason)`, where `reason` is one of `deleted`, `suppressed`, `do_not_contact` or `no_email`, checked in that order. It uses one indexed query for the contact and its addresses, plus one for the suppression list.
- `CONTACTABLE_SQL` (`p.do_not_contact = false and p.deleted_at is null`) is the queue predicate. "Följ upp idag" (`crm.follow_ups.queue`) applies it to every kind of follow-up, and a contract test pins it.
- `on_do_not_contact_set` runs in the transaction that sets "Kontakta inte". It closes the contact's open automatic follow-ups with the resolution `do_not_contact`.

An objection (GDPR art. 21) is absolute, but the person may still need an answer to their own question. A draft for a contact marked "Kontakta inte" therefore needs `override_reason` (the dialog asks "Personen har invänt mot att bli kontaktad. Skapa utkast ändå?"). Without it the answer is 409 `do_not_contact` with `details.overridable`. The reason is stored on the draft (`email_drafts.dnc_override_reason`) and shown on it in the timeline, and `privacy.dnc_override` is audited. A Cc who objected cannot be overridden. The CRM still never sends (R1).

**Art. 14 information.** `{integritetslänk}` in a template is the organization's `privacy_notice_url` (Inställningar → Integritet). Without one, the preview and the compose dialog say "Ingen länk till integritetsmeddelande är angiven. Lägg till den under Inställningar → Integritet.". "Informerad om behandlingen" (`privacy_info_provided_at`) can be set in two ways:
- by hand, with "Markera som informerad";
- by send detection (#81), only when a prepared draft was really sent and the sent body still contains the link. A user may have removed the link before pressing Send.

**Batch outreach** (later, R9) must apply `can_contact` per recipient and report the recipients it skipped.

`GDPR_SUPPRESSION_KEY` is optional for running the app, but **permanent erasure is refused in staging and production until it is set** (503 `erasure_not_configured`, "Permanent radering är inte aktiverad på servern ännu", nothing touched), and so is `crm gdpr-replay-erasures`. No erasure is ever recorded under a throwaway key. When set it must be at least 32 characters ([secrets.md](../secrets.md)). Rotating it invalidates every stored hash, and the plain addresses no longer exist, so rotation needs a plan (keep the old key and check against both until the list is rebuilt). Do not rotate it casually.

## Erasure journal and restores

A backup taken before an erasure still holds the person, and a database restored from it does not know the erasure happened. So every erasure appends one JSON line to `GDPR_JOURNAL_DIR/YYYY-MM.jsonl` (default `/var/lib/crm/gdpr-journal/`):

```json
{"erasure_id": "...", "org_id": "...", "contact_id": "...", "email_hashes": ["..."], "erased_at": "..."}
```

- The line is written and fsynced **before** the transaction commits. If it cannot be written, the erasure is aborted with nothing deleted (503 `erasure_journal_unavailable`: "Raderingen kunde inte slutföras. Försök igen.").
- If the commit fails after the line was written, the line stays. A later replay then erases the person, which is what the admin asked for.
- The directory must be writable by the app and readable by `crm-backup`. `deploy/provision.sh crm` creates it and gives the backup user read access with ACLs (run it again after creating the `crm-backup` user). The app creates the files 0640: a new file's ACL mask is its mode's group bits, so with 0600 (as before the security review of 2026-12-12) crm-backup could not read them and every backup run after the first erasure failed; provision.sh gives existing files group read. Every backup run uploads it, encrypted, to `crm/journal/` on the Storage Box, and never prunes it ([operations.md](../operations.md#backup-och-återställning)).

After any restore, before anyone uses the app:

```bash
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm gdpr-replay-erasures --since 2026-12-01T01:30:00Z
```

For every journal entry at or after the restore point it erases the contact again (by id, and any other contact with one of the entry's address hashes) and re-inserts the suppressions. Each replayed erasure writes `gdpr.erasure_replayed`. Running it twice changes nothing. It exits with 1 when a journal line could not be read.

The journal also records organizations deleted after offboarding (#118): `{"kind": "org_purge", "org_id": ..., "purged_at": ...}`, written before the first row goes. The same replay deletes such an organization again if the restore brought it back, before replaying the erasures (`organizations_purged` in its report; [runbook](../runbooks/offboard-organization.md)).

Backups themselves expire after 30 days plus 7 days of snapshots (#110), so an erased person is gone from every backup within the 40 days the DPA promises.

## Retention review ("Gallring")

Storage limitation: a prospect who never answered should not be kept forever on the basis of legitimate interest. The CRM flags such contacts for an admin to decide; **it never deletes on its own** (R4, #117).

Code: `src/crm/privacy/activity.py`, `src/crm/privacy/retention.py`, `src/crm/worker/jobs/retention_scan.py`, `src/crm/api/retention.py`; migration `0043_retention_review.sql`.

### What counts as activity

`touch_contact_activity(conn, organization_id, contact_ids)` is the one definition. It sets `people.last_activity_at` and clears a retention flag. It is called from:

| Activity | Where |
|:--|:--|
| The contact is created | column default |
| A member edits the contact (inline or the full form), its addresses or its privacy fields | `crm.kunder.people`, `crm.privacy.contacts` |
| A note or a task is linked to the contact | `set_link` in `crm.kunder.notes` and `crm.kunder.tasks` |
| A deal with the contact is created or changed | `crm.kunder.deals` |
| A synced message to or from the contact is stored | `crm.mail.repo.messages_internal` |
| An email is prepared for the contact | `prepare` in `crm.mail.drafts` |

Not wired yet, because they do not exist or are bulk paths: bulk edits from the record table, imports that update an existing contact (#60), manual outreach logging and completed follow-ups (#88, #91). The issue that adds each of them adds its one-line call.

`last_activity_at` is bookkeeping: it is written at most once per contact and hour, is excluded from field history, and does not change `updated_at`, so a mail sync never causes a stale-write conflict for a member who is editing the contact. Existing contacts were backfilled from their latest history entry.

### The nightly scan

`retention_scan` runs at 03:30 Europe/Stockholm with a heartbeat (`crm ops-status` shows it). For each organization, in its own transaction, one `UPDATE` flags the contacts whose last activity is older than "Gallra efter (månader)" (`stale_after_months`, default 24), unless:

- an admin chose **Behåll** and that date has not passed;
- the contact is the contact of a deal that is open, or in an exempt stage;
- the contact's company has an exempt status;
- the contact is soft-deleted or already flagged.

Exemptions are the privacy settings `retention_exempt_stage_ids` and `retention_exempt_company_statuses`, set under Inställningar → Integritet → **Undantag från gallring** (#383). Each has two choices:

- **Standard** (stored as `null`): stages that mean a won deal, and the company statuses `customer` and `sponsor`. The defaults follow later pipeline changes, so a won stage added later is exempt too.
- **Välj själv**: the ticked stages and statuses, starting from the defaults. With nothing ticked, only open deals are exempt.

Open deals are always exempt, so their stages show ticked and cannot be changed. `PUT /api/o/{org}/settings/privacy` (and the generic settings-section endpoint) only accepts the organization's own stages and company status values, else `422 invalid_field`. A stage or status deleted after it was chosen does not block a later save, and the settings page drops it the next time it saves.

### The review

Inställningar → Integritet shows "{n} kontakter att granska för gallring" and links to **Gallring** (`/o/{org}/settings/privacy/retention`, also in ⌘K). Org admins only (`gdpr.erase`).

- **Behåll**: a date (default 12 months ahead) and a required reason. Sets `retention_keep_until` and `retention_keep_reason`, clears the flag; both are in the contact's history, and each contact gets the audit entry `privacy.retention_kept`.
- **Radera permanent (GDPR)**: the erasure above with the reason **Gallring**. For several contacts at once it is one typed `RADERA`, one request (`POST /api/o/{org}/privacy/retention/erase`, counted once against the `gdpr_erasure` rate limit), one transaction, and one erasure log entry, audit entry and journal line per contact.
- Both take at most 100 contacts, all of them flagged contacts of this organization.
- Empty state: "Inga kontakter behöver granskas just nu."

## Newsletter consent and the marketing suppression list

Who may get the newsletter is recorded per address, with proof, and who said no is remembered permanently (#138). Nothing here sends anything (R1): the newsletter sync (#141) and batch outreach drafts (#144) only read it.

Code: `src/crm/newsletter/` (`consent.py`, `eligibility.py`, `entities.py`, `ip_purge.py`, `settings.py`, `terms.py`), `src/crm/api/newsletter_consent.py`, `src/crm/worker/jobs/consent_ip_purge.py`; migration `0062_newsletter_consent.sql`.

### Consent records (`marketing_consents`)

One row per signup or attestation, never edited away: a consent ends by its status (`withdrawn`, `expired`) and stays as evidence. At most one `pending` or `confirmed` row per address and channel (partial unique index).

- **Dubbel opt-in** (`double_opt_in`): `record_signup` stores the address, the exact consent text and its version, the source, the time and, when the organization keeps it (the newsletter setting `store_consent_ip`, on by default; Inställningar → Nyhetsbrev: Allmänt, #139), the IP address and user agent; the row is `pending`. `confirm_double_opt_in` makes it `confirmed` and lifts every open suppression of the address (the rows stay, with `lifted_at` and `lifted_by_consent_id`). A new signup for the same address lets an earlier pending row expire.
- **Befintlig kund** (`existing_customer`, the Swedish marketing act's customer exception): a member attests it on the contact, with "kund sedan" and that the chance to opt out was offered when the address was collected. Refused unless the contact's company is a customer (company status option `customer`, or a won deal), the address is not suppressed and no active consent exists. It counts only while the company is still a customer. Ending it (`DELETE`) withdraws it with source `crm_manual` and adds no suppression: the person did not say no.
- A legal basis on the contact alone ("Berättigat intresse") never puts anyone in the audience.

`email_hash` is the keyed hash of #116 (`GDPR_SUPPRESSION_KEY`); `email` is the plain address the consent was given for. Field history covers every column except the IP address, user agent and hash, and shows on the contact's timeline.

### The marketing suppression list (`marketing_suppressions`)

Per organization, keyed hashes only, never an address or a contact id. Reasons: `unsubscribed`, `hard_bounce`, `complaint`, `manual_opt_out`, `erased`, `admin_block`.

- Every withdrawal adds exactly one suppression with the matching reason; adding a suppression withdraws the address's live consent. Either takes effect at once.
- Append-only: the app role may insert and set `lifted_at`/`lifted_by_consent_id`, nothing else (no `UPDATE` of other columns, no `DELETE`, no `TRUNCATE`; a trigger blocks hard deletes for the owner role too). Only a new double opt-in lifts a suppression.
- A GDPR erasure never removes a suppression row.
- Admins (`org.settings.update`) can list the list (reason, time, the first 12 characters of the hash), check one address (rate limited, `newsletter_suppression_check`, audited without the address) and block an address (`admin_block`; an address that already has a live suppression gets that row back with `already_suppressed: true` and nothing is added, #301). The list shows each row's note. Members can opt a contact out of every address ("Avregistrera från nyhetsbrev", `manual_opt_out`).

`is_suppressed`, `newsletter_audience_sql` and `batch_draft_skip_reason` in `crm.newsletter.eligibility` are the single source of truth for #141 and #144.

### The status in the UI (#139)

- The contact's record page has a "Nyhetsbrev" section with the status chip, the consent proof (IP address and user agent for admins only), "Avregistrera från nyhetsbrev och utskick" and the existing-customer basis. Admins have Inställningar → Nyhetsbrev: Spärrlista (hash prefixes, check, block; nothing can be deleted) and Nyhetsbrev: Allmänt (`store_consent_ip`).
- `crm.newsletter.status` gives each contact one status: `subscribed`, `existing_customer`, `pending`, `none` or `suppressed`. Under `suppressed`, the chip says why: unsubscribed, bounced, complaint or blocked. An open suppression of **any** of the contact's addresses wins.
- The people list shows it as the optional column "Nyhetsbrev" and the badge "Spärrad för utskick". Deal cards show the badge for a suppressed primary contact.
- Suppressions are keyed hashes, and many have no consent row to join through (an opt-out of someone who never subscribed, an admin block). The database alone therefore cannot say which contacts a suppression hits:
  - The page's rows get their status in Python, by hashing their addresses (`people.present`).
  - The filter `newsletter_status` is a `DeferredSQL` registry field. When a list, bulk selection or export filters on it, `crm.records.query.prepare_fields` hashes every live address of the organization once and passes the matching contact ids to SQL.
  - Running the placeholder without that step raises instead of returning a wrong list.

### Erasure

An erasure deletes the subject's consents (by contact, by address and by hash; `marketing_consents` is an erasable table) and adds one `erased` suppression for every address that has no open suppression, next to the GDPR suppression of #116. Earlier suppressions stay as they were. If the person is re-created later, the GDPR suppression refuses it (409), and anything that slips past (a restore, a direct insert) is still suppressed for marketing.

`unconfirmed_signup_purge` is the reason the newsletter uses to remove a signup that was never confirmed: it removes the rows but adds **no** suppression of either kind and journals no hashes (`"suppress": false`), so the person may sign up again; a replay keeps it that way. Admins cannot choose it in the erasure dialog.

The contact's data export includes `nyhetsbrev.json`: its consents with their proof and the suppressions of its addresses.

### The IP purge

`consent_ip_purge` runs daily at 03:45 Europe/Stockholm and clears the IP address and user agent of consents withdrawn or expired more than 24 months ago, per organization in its own transaction, with one `newsletter.consent_ip_purged` audit entry (the count) when anything changed. Heartbeat `consent_ip_purge` (24 h).
