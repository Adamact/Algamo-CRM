# Exports (#64)

Two exports, one serializer. Nothing is stored on the server: files are built in memory
or streamed into the response (`Cache-Control: no-store`, `X-Accel-Buffering: no`), and
the CRM never e-mails them anywhere (R1).

## View export: "Exportera"

`POST /api/o/{slug}/export/view` (permission `export`: owner, admin, member; rate limit
`export` per user). Entry points:
- "Exportera" in every list's toolbar;
- "Exportera markerade" in the bulk bar;
- ⌘K "Exportera vy", shown while a list is open.

- **What the user sees.** The client sends the view's state, unsaved changes included:
  search, filters, sort and the visible columns in order ("Inkludera dolda kolumner"
  adds the rest). It also sends the headers and select labels it shows, in the UI
  language. The server pages through the record table's own `list_records` (#38) with
  its cursor, so filters, sort, org scoping and soft-delete rules are the table's.
- **Ticked rows** (`ids`) only narrow the organization's own rows.
- **Limit.** More than 20 000 rows is a 422, `export_too_many_rows`.
- **Cells** (`crm.export.serialize`) mirror `cells.tsx`:
  - select values are shown as labels; members and relations by name;
  - dates are real dates;
  - an amount is a number in kronor plus a separate currency column;
  - phones use the display format.
- **Formats:**
  - Excel (.xlsx), from `crm.export.xlsx`, a small writer on `zipfile`. Text is always
    an inline string cell, so a formula stays text and needs no `'` prefix. Numbers
    and dates are typed.
  - "CSV för Excel (semikolon)": BOM, `;` and a decimal comma.
  - "CSV (UTF-8, komma)".

  In both CSVs, text is escaped with `crm.common.csv_safe`; numbers are never escaped.
- **Audit:** `records.exported` (rows, format, entity type, selected only), written in
  the transaction that read the rows.

## Organization backup: "Exportera all data"

`POST /api/o/{slug}/export/backup` (permission `records.export`: owner, admin; rate limit
`org_export` per organization). It is in Inställningar → Data och export.

- **The zip:**
  - `README.txt` (Swedish and English) and `manifest.json` (row counts, who, when, app
    version);
  - one CSV per exporter in `crm.export.registry`;
  - `members.csv` (name, email, role; no authentication data);
  - `custom_fields.json`.
- **Rows:** soft-deleted and merged rows are included with `deleted_at` and
  `merged_into_id`. Custom fields become `cf_<key>` columns.
- **Adding a table:** another epic calls `register_backup_exporter(file, table,
  exclude=...)`.
- **Deny list:** columns are read from the database. Any column whose name matches
  `token|secret|password|hash|refresh|access_key|session` is dropped, whatever the
  exporter says. Mail tables, staging values (`import_rows`), merge snapshots and GDPR
  hashes are not exported.
- **Streaming:** each table is read through a server-side cursor in batches of 1 000
  rows, in one org-scoped transaction, filtered on `organization_id` on top of RLS.
  Each batch is compressed and handed to the response as it is written
  (`crm.export.zipstream`), so memory stays flat.
- **Audit:** `export.backup` records the row counts per file. It is written before the
  stream starts, in the request's own transaction.
