# Parsing import files in the browser

CSV and Excel files are parsed **in the browser**, in a Web Worker (#55). The raw file never reaches the server, a disk or any browser storage. Only the columns the user maps later go to the staging API (#54). The parser has no UI. The import wizard (#56, `/o/:orgSlug/importera`) uses it: step 1 sends only file metadata (name, size, SHA-256, sheet, header row, encoding, delimiter, shape and row count) and resumes a draft after a reload by matching the SHA-256 of the file picked again.

## Where it lives

`frontend/src/features/import/parse/`:

| File | Role |
|:--|:--|
| `parseClient.ts` | What the wizard uses: `createParseClient()` with `inspectFile(file)`, `readSheet(file, options)` and `cancel()`. `PARSE_ERROR_KEYS` maps refusals to i18n keys. |
| `parse.worker.ts` | The worker: reads the `File` and runs the core. It makes no network request and touches no storage. |
| `parse.ts` | The core over a name and bytes: `inspectBytes`, `readSheetBytes`. The tests call it directly. |
| `csv.ts`, `xlsx.ts`, `sheetData.ts`, `headerDetection.ts`, `zipGuard.ts`, `types.ts` | Decoding, workbook reading, header detection, the zip-bomb check and the shared types. |

The main thread loads only `parseClient.ts` and `types.ts`, about 1 KB. SheetJS, PapaParse and fflate are bundled into the worker chunk, which Vite emits as an ES module worker (`new Worker(new URL('./parse.worker.ts', import.meta.url), { type: 'module' })`). The CSP's `default-src 'self'` allows it.

## What it returns

- **`inspectFile`:** `{ kind, sizeBytes, sha256, sheets: [{ name, hidden, rowCountEstimate }], detectedEncoding?, detectedDelimiter? }`.
- **`readSheet`:** `{ headers, rows, warnings, headerRowIndex, preview? }`. The options are `sheetName`, `headerRowIndex`, `encoding`, `delimiter`, `maxRows` and `previewRows`. With `previewRows`, `preview` holds the sheet's first rows as text from its first row (the same numbering as `headerRowIndex`), for the wizard's raw preview.
- **A cell:** `{ text, raw?, type, numberFormat? }`.
  - `text` is what Excel shows.
  - `raw` is the number behind it, the boolean, or for a date (`type: 'd'`) its ISO date.
- **Warnings:**
  - `ragged_row`: a row with too few or too many fields, padded or cut. It carries the row number.
  - `row_limit_reached`: the sheet has more than 10 000 data rows.
  - `number_precision_risk`: a number of 11 digits or more that is shown in scientific notation. It carries the row and column.

## The rules

- **Files:**
  - **Accepted types:** `.csv`, `.tsv`, `.txt`, `.xlsx`, `.xlsm` and `.xls`, up to 15 MB. Anything else is refused before parsing (`unsupported_type`, `too_large`).
  - **Macros** never run, and formulas are never evaluated: a formula cell returns the value Excel cached.
- **CSV:**
  - **Encoding:** UTF-8 with or without a BOM, or UTF-16 LE with a BOM. A file that isn't strict UTF-8 is read as Windows-1252.
  - **Delimiter:** a first line `sep=;` names it and is skipped. Otherwise the parser sniffs `;`, `,`, tab and `|` by the most consistent column count over 50 lines.
  - **Text** is NFC-normalised.
- **Workbooks:**
  - **Dates** come from the raw serial, honouring the workbook's 1900 or 1904 date system, without local time. A date never shifts by a day, whatever the time zone.
  - **Merged cells** repeat their value across the range.
  - **Trailing empty rows and columns** are trimmed.
  - **Hidden sheets** are listed with `hidden: true` and can still be read.
- **Headers:**
  - **Detection:** the header row is the first row with at least two non-empty cells, of which at least half are non-numeric and at least half are distinct. The last rule skips a merged title or group row. The caller can override it.
  - **Naming:** an empty header becomes `Kolumn 3`, and a repeated one becomes `E-post (2)`.
- **Safety:**
  - A workbook whose parts declare more than 200 MB unzipped is refused before anything is inflated.
  - A parse that runs for more than 60 seconds terminates the worker. Both cases give "Filen kunde inte läsas." (`unreadable`).
  - `cancel()` terminates the worker and drops the file.

## Dependencies

- **SheetJS CE 0.20.3**, pinned to the tarball from `cdn.sheetjs.com`. npm's `xlsx@0.18.5` is unmaintained and has known CVEs, and a test checks the lockfile.
- **PapaParse** for CSV, after decoding the bytes ourselves.
- **fflate** for the zip size pre-check.

The tests run against the fictional fixtures in [`tests/fixtures/import/`](../../tests/fixtures/import/README.md).

## Mapping columns (#57)

- **Targets:** `GET /api/o/{slug}/imports/targets?shape=` (`src/crm/imports/targets.py`) lists, for the caller's organization only, what each entity of the shape can take:
  - **Standard fields:** the names the staging step reads, plus `full_name`, `extra_email`, `address`, `company_name` and `owner`, which the commit step (#60) resolves.
  - **Org-specific:** active custom fields as `cf_<key>`, the active options of select fields, pipeline stages for Steg, and active members for Ansvarig.
- **Auto-mapping** runs in the browser (`frontend/src/features/import/mapping/`):
  - **Header:** `fold.ts` normalizes it (lower case, punctuation removed, an explicit å/ä/ö fold table rather than Swedish collation). It's then looked up in `headerSynonyms.json`, which covers Swedish and English names and the Outlook and Google export headers, also without a "(…)" part.
  - **Fallbacks:** next the org's custom field labels, then the values (`sniff.ts`: at least 80 % emails, org.nr, URLs, LinkedIn URLs or phone numbers).
  - **Conflicts:** a target that takes one column goes to the best guess, and the others become "Ignorera".
  - **`mappingProblems`:** reports a missing required field or a target mapped twice.
- **Value and owner matching** (`valueMatch.ts`):
  - **Select values:** matched by label, ignoring case and å/ä/ö, then by `valueSynonyms.json`, keyed by option label so organizations can add their own.
  - **Owners:** matched to active members by email, then full name, then a first name only one member has.

### Step 2 "Mappa kolumner" (`MappingStep.tsx`)

- **Layout:** one tab per source.
  - Each column shows its header, three sample values, a target grouped "Företag", "Kontaktperson", "Affär" and "Övrigt" ("Ignorera", "Lägg i anteckning"), and a status ("Automatiskt mappad", "Manuellt mappad", "Ignoreras").
  - A missing required field or a target mapped twice shows an error banner and disables "Nästa: Granska".
- **Value and owner panels:** a column mapped to a select field (Steg, Källa, select custom fields) opens a panel of its distinct values (at most 100). The owner panel lists active members, "Ingen ansvarig" and "Lägg i anteckning", which writes "Tidigare ansvarig: X" into the note.
- **Personnummer guard:** runs before anything is sent, on every mapped column, including "Lägg i anteckning".
  - "Hoppa över kolumnen" (the default) sets the column to "Ignorera".
  - "Importera ändå" is offered to org admins only. It's stored in the batch's `options.personal_id_columns_acknowledged` and audited. The API refuses it (403) from anyone without `org.settings.update`.
- **On "Nästa: Granska"** (`stageRows.ts`):
  - **Saving:** each source's `column_mapping` is saved: `{version: 1, columns, notes, values, owners, headers, targets, manual}`. The API reads `columns` (`c1` → entity and field). The rest lets the wizard resume.
  - **Staging:** the mapped columns are then staged in chunks of at most 500 rows and about 850 KB. Select values are sent as option values, owners as member ids, and the note as one `note` cell (`Kolumnrubrik: värde` lines) that fills the primary entity's `import_note`.
  - **Not sent:** ignored columns are never part of a request.
  - **Re-staging:** chunk 0 replaces what the source had staged, so going back and changing the mapping re-stages it.

### Creating fields and options, and the templates (#57)

- **"+ Skapa nytt fält…"** in the target select (org admins only, `CreateFieldDialog.tsx`) creates a custom field through `POST /custom-fields` (#47), which keeps its history and audit.
  - **Prefilled:** the label is the column header, and the type is guessed by `inferType.ts`: Ja/Nej, Datum, Tal or Webbadress when every value is one; Val for at most 20 distinct values that repeat; Text otherwise. A select field starts with the column's distinct values as options.
  - **Afterwards:** the column is mapped to the new field.
- **"+ Skapa alternativet ”X”"** in the value panel (org admins only, `createOption.ts`) adds a value as an option:
  - Bransch and Källa: through `POST /field-options` (#35)
  - a select custom field: through `PATCH /custom-fields/{id}` with `options`
  - Steg: none (stages are set up under the pipeline settings)
- **Members** see neither choice, and the APIs answer them with 403.
- **Templates** (`templates/buildTemplate.ts`, `TemplateDownloads.tsx`): Kunder, Kontaktpersoner and Affärer, as Excel or as CSV (semicolon, UTF-8 with BOM). They're in step 1 and in the guide.
  - **Headers:** auto-mapped exactly (a test re-uploads each template and expects 100 %), followed by the org's active custom fields.
  - **Example rows:** two fictional rows (`example.com` and `example.org`, PTS fiction numbers). Select columns use the org's own options, and Ansvarig its first member.
  - **"Instruktioner" sheet:** describes each column and lists the allowed values for Steg, Källa, Bransch and select custom fields.
  - **Built in the browser:** SheetJS is loaded only when an Excel template is downloaded.

## Reviewing staged rows (#58)

Step 3 "Granska" (`features/import/review/`) shows what the staging API (#54) made of the mapped rows. It is reachable directly as `/o/:orgSlug/importera?batch=<id>&steg=granska`.

- **Rows** come from `GET /imports/{id}/rows`, keyset-paged 200 at a time (`useStagedRows.ts`). There is one grid per entity: a `contacts_with_company` row is staged as a contact and a company, and the "Företag" / "Kontaktpersoner" chips switch between them. The filter chips and the file filter are server-side filters (`status`, `source_id`).
- **The grid** (`ReviewGrid.tsx`) is a plain `<table>` with fixed 40 px rows. Only the rows in view, plus 8 above and below, are in the DOM; spacer rows keep the scroll height. The next page loads when the visible end comes within 60 rows of the last loaded one. No virtualization library is used.
- **Columns** are the fields the sources map for the entity, in the targets' order (`columns.ts`). The import note has no column. A contact's "Fullständigt namn" shows as Förnamn and Efternamn, the way it is stored. An invalid value is stored only in its issue (`input`), and the cell shows that text.
- **Editing** sends `PATCH /rows/{id}` with the new text. The server normalizes and validates it again and answers with the row, which replaces the one in the cache. Ansvarig and select fields are not editable here: they hold ids chosen in step 2.
- **Issue codes** become Swedish text through `issueLabels.ts`. Errors are red and warnings amber. A row-level issue (`field: ''`, such as a missing name) shows on the status icon.
- **"Ladda ner felrapport"** pages through the `error` and `warning` rows and builds a CSV in the browser (`errorReport.ts`). It has columns Rad, Källa, Kolumn, Värde and Problem, is UTF-8 with a BOM, uses `;` between cells, and escapes every cell with `escapeCsvCell` (#53). Nothing is stored on the server.
- **"Nästa: Importera"** needs at least one row that is neither an error nor excluded. Rows with errors are never imported unless they are fixed or excluded.

## Planning: matching, dedupe and links (#59)

"Analysera" (`POST /imports/{batch_id}/analyze`) runs `crm.imports.planner` over the
batch's staged rows. A batch with more than 2 000 plannable rows is planned by the worker
job `analyze_import_batch`, and the client polls the batch until it is `planned`.
Planning writes staging columns only: `planned_action`, `match_record_id`,
`match_reason`, the link keys in `values`, `issues` and `status`, plus the batch's
`counts.plan`. It never writes a business table, history or the audit log.

- **Keys** (`crm.dedupe.match_keys`): for companies the org.nr is strong; the domain is
  strong unless two different org.nr meet (a corporate group); the name is weak. For
  contacts, email and LinkedIn are strong; name at the same company is weak. For deals,
  name at the same company is weak. Free-mail domains never count, and neither do the
  domains in Inställningar → Dubbletter (`dedupe` settings section), which #42's
  duplicate check also honours.
- **In the batch**: rows with the same strong key are one record. The first row (source
  order, then row number) is the primary; later rows get `skip` / `in_batch` with
  `in_batch_duplicate`. Values merge as "first non-empty wins", and a different
  non-empty value is the error `in_batch_conflict`.
- **Existing records** (`crm.dedupe.matcher`, merged records followed to the survivor):
  one strong match gives `update`, or `restore_and_update` for a record in the
  Papperskorg (`skip` / `deleted` when "Återställ borttagna" is off). Strong matches to
  two records give `ambiguous_match` until the user picks one. Weak-only matches give
  `create` with `possible_duplicate`.
- **Links** (`crm.imports.linking`): a contact links to the company on its own row, then
  to the batch's or existing companies by domain, then by name (`linked_by_name`). An
  unknown name becomes one stub company row (`group_key` `stub:…`, `match_reason`
  `stub`), or `company_not_found` when "Skapa saknade företag" is off. A deal links to
  its row's company and contact. Links are stored as `company_group_key` /
  `contact_group_key` (the primary row's group) or `company_id`.
- **Overrides** (`PATCH …/rows/{row_id}/action`): `create`, `update` with a `record_id`
  of the same type in the caller's organization, `skip`, or `auto`. Every later run
  keeps the choice (`action_overridden`, `match_reason` `user`).
- **Diff** (`GET …/rows/{row_id}/diff`): the fields an update changes after the update
  policy (`crm.imports.update_policy`). `fill_empty` only fills empty fields;
  `overwrite` replaces values that differ. Neither ever clears a value, and email
  addresses are only ever added.
- **In "Granska"**: step 3 runs "Analysera" when it opens a draft batch, and polls the
  batch while the worker plans a large one. The "Åtgärd" column (`ActionCell`) shows the
  plan from `planned_action`, `match_reason` and `match_record` (the target record's name,
  which the rows endpoint attaches, always from the caller's organization). It also
  offers the override dropdown; "Uppdatera befintlig…" opens `RecordPicker` on the ⌘K
  search. An update row's "Visa ändringar" shows `RowDiff` below the grid, since the grid
  virtualizes fixed-height rows. `UpdatePolicySelect` edits the batch's options and plans
  again. An override plans again too. Any other edit leaves "Analysera igen" to the
  user, and "Nästa" needs a current plan. The rows endpoint filters on `action`
  (`create`, `update` including restores, `skip`) for the chips "Nya", "Uppdateras" and
  "Hoppas över".

## The commit: "Starta import" (#60)

"Analysera" (#59, `POST /imports/{id}/analyze`) is the dry run: it writes staging only. `POST /imports/{id}/commit` (`{confirm_updates}`; required when the plan updates records) marks rows the plan skips `skipped`, moves the batch to `committing`, writes `import.started` and enqueues the worker job `import_commit` with the job id `import-commit:{batch_id}`, so two tabs enqueue once. A batch without a finished chunk for 2 minutes is "Pausad"; calling `/commit` again enqueues it under a new id.

The job (`crm.imports.commit.run_chunk`) takes the next 250 rows (companies, contacts, deals; then source order) in **one** transaction under `pg_advisory_xact_lock(hashtext('import:' || batch_id))` with `FOR UPDATE SKIP LOCKED`, and marks each row `committed` or `failed` in that same transaction: a retried or second worker never applies a row twice. Each row is written in a savepoint through the KUN services with the history context of its file row (actor `import` = the importing user, `source_ref` = the batch id, `source_detail` = file, sheet, row). Per row:

- `create`: matched again first. A strong match that appeared since the plan fails the row with `changed_since_review` ("Ändrad sedan granskningen"). Likely duplicates (#42) are not asked again: the plan showed them. Contacts are created with the provenance `import` / "kunder_2024.xlsx (rad 14)" (#111), so a create is one `created` event.
- `update` / `restore_and_update`: the update policy decides the fields (`field_diff`); only changed fields are written, through the services' inline edit (one history diff per field), and kept as `previous_values` / `applied_values` for the undo (#61).
- Links to companies and contacts of the batch resolve through the `result_record_id` of the row with that group key (or, for a row skipped on purpose, the live record it matched).
- `import_note` becomes one note "Importerade uppgifter" on the record.

At the end the batch is `committed` or `partially_committed`, with `counts.result`, `committed_at` and `undo_expires_at` (30 days); values of rows that were not imported are cleared and `import.committed` is written. Logs carry the batch id and counts, never a value. The record lists filter `{"field": "import_batch", "op": "is", "value": <batch id>}` ("Visa importerade kunder") resolves through `import_rows.result_record_id` in SQL.

## Importhistorik and "Ångra import" (#61)

`/o/:orgSlug/importera/historik` lists every batch of the organization (keyset-paged
`GET /imports`), with who imported it ("Tidigare medlem" once they left), the files, the
result and a status chip. "Pausad" (committing, no chunk for 2 minutes) and "Kan inte
längre ångras" (past `undo_expires_at`) are derived in the client. The detail page shows
the options, the result and every row with the record it wrote (`result_record`, "I
papperskorgen" once deleted); after the 30-day purge the values read "Rensad efter 30
dagar". Inställningar → Import links to it.

Resume ("Fortsätt import") and undo are for the importer or an org admin
(`repo.assert_may_manage`); a creator who left is no member, so then only admins can.

The undo (`crm.imports.undo`, job `import_undo`, job id `import-undo:{batch_id}`):

- `GET /imports/{id}/undo-preview` counts what would happen and lists the conflicts;
  `POST /imports/{id}/undo {include_conflicts}` moves the batch to `undoing` (409
  `import_not_undoable` / `import_undo_expired`).
- The job undoes deals, then contacts, then companies, 250 rows a chunk, each chunk one
  `system_tx` under the batch's advisory lock with a cursor in `progress.undo`, so a retry
  or a second worker never undoes a row twice. Finally `undone`, `undone_at`,
  `undone_by_user_id` and the audit `import.undone` with the counts.
- Everything goes through the KUN services with history `source = 'import_undo'`,
  `source_ref` = the batch, the file names in `source_detail` and the undoing user as
  actor: the timeline says "Anna ångrade importen från kunder_2024.xlsx". Nothing in
  history is deleted or rewritten.
- Created records go to the Papperskorg unless they changed after the import (a history
  event from another source, or a new note, task, deal, contact or address); those are
  kept unless "Ta bort även poster som ändrats efter importen" was ticked.
- Updated fields go back to `previous_values` only while the record still holds the
  imported value (compared like the update policy does); a contact's provenance too.
  Addresses the import added are removed while present and not primary; records restored
  from the Papperskorg go back in; "Importerade uppgifter" notes are deleted.


## Saved column mappings (#66)

"Spara mappning…" in the mapping step stores the active source's mapping as a named,
org-scoped template (`import_mapping_templates`, `/api/o/{slug}/import-mappings`): per
header its target, the select-value choices and the owner choices. Custom fields are
`cf_<key>` and options their `value`, never labels, so renaming a field or option keeps
a template working.

On entering the step, `GET /import-mappings/suggest?shape=&headers=` offers the template
whose `header_fingerprint` (SHA-256 of the sorted, folded headers) equals the file's,
else the one with the largest share of its headers in the file, from 80 %: "Den här
filen liknar ”Mässlista”. Använd sparad mappning?". The server folds headers exactly like
`fold.ts`; both are tested against `frontend/src/features/import/mapping/foldVectors.json`.

`applyTemplate.ts` matches columns by folded header (in order for repeated headers).
New columns stay "Ignorera", and the template's absent headers are counted ("1 kolumn
i mallen saknas i filen"). A field, option or member that no longer exists is listed
under "Finns inte längre" and falls back to "Ignorera", no value or "Ingen ansvarig".

Inställningar → Sparade mappningar lists, renames, deletes (soft) and restores
templates. Each change writes field history (the name; the mapping and headers are
excluded, since select values and owner names come from the file) and an
`import_mapping.*` audit entry. Everything needs the `import` permission.

