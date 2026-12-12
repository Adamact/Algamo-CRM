# Import fixtures

The shared, messy test files for the import, export and cleanup issues (#52). **Every value here is invented.** Nothing comes from a real spreadsheet, and nothing may be added by hand: change [`scripts/fixtures/build_import_fixtures.py`](../../../scripts/fixtures/build_import_fixtures.py) and run it.

```bash
uv run python scripts/fixtures/build_import_fixtures.py
```

The output is deterministic, so running it again leaves no git diff on any machine. It uses fixed document properties and dates, and the workbooks hold stored (uncompressed) parts with fixed zip metadata, because deflate output differs between zlib builds. `tests/unit/test_import_fixtures.py` checks that, and checks the quirks listed below. `.gitattributes` stores the CSV files byte for byte (`-text`), so CRLF line endings, Windows-1252 and the BOM survive a checkout.

## Where the values come from

| Data | Rule |
|:--|:--|
| Company names | "Exempel …", "Testbygg …", "Påhittade …", "Fiktiva …", "Demo …" (as in `src/crm/fictional/`) |
| Emails | Reserved domains only: `example.com/.org/.net` and `*.example` ([RFC 2606](https://www.rfc-editor.org/rfc/rfc2606)) |
| Phone numbers | PTS's series reserved for fiction ("nummer för fiktiv användning"), the same list as `crm.fictional.phones.FICTION_PHONE_RANGES` |
| Organisationsnummer | Start with 4, a group no real organisation number uses (`crm.fictional.orgnr`). Valid check digits, except where a file tests invalid ones |
| Personnummer | None. The guard fails on any personnummer with a valid check digit, fixtures included |

## The guard

`uv run python scripts/check_guardrails.py` (CI job `guardrails`) checks these files like the rest of the repository:

- the email and personnummer rules for every line of a CSV, including Windows-1252 ones;
- the same rules inside every cell, formula, document property and leftover shared string of an `.xlsx`/`.xlsm` workbook (`scripts/guardrails/spreadsheet_fixtures.py`);
- the phone rule for UTF-8 files under `tests/`.

A finding names the file, sheet and cell, never the value. Data files (`csv`, `xlsx`, `vcf`, `zip` and the like) may only be tracked under `tests/fixtures/` and `docs/**/examples/`.

## The files

| File | What it tests |
|:--|:--|
| `kunder_semikolon_win1252.csv` | A Swedish Excel save: a `sep=;` hint line, `;` as the delimiter, Windows-1252, å/ä/ö in names and cities, amounts like `12 500:-` with non-breaking-space thousand separators, a URL in three spellings |
| `kontakter_utf8_bom.csv` | UTF-8 with a BOM, `,` as the delimiter, one name in decomposed Unicode (NFD, as macOS writes it). Its "Företag" values match the companies in `kunder_semikolon_win1252.csv` |
| `outlook_kontakter_export.csv` | Outlook's contact export with Swedish headers (Förnamn, Efternamn, E-postadress, Företag, Befattning, Telefon (arbete), Mobiltelefon, …), every field quoted, Windows-1252 |
| `google_contacts_export.csv` | Google Contacts' "Google CSV": English headers (First Name, E-mail 1 - Value, Organization Name, …), several values joined with ` ::: `, a row with only a company |
| `openoutreach_leads.csv` | OpenOutreach's `find` export (#274, [docs/leads/openoutreach.md](../../../docs/leads/openoutreach.md)): its fixed English header (`email, first_name, last_name, company, title, website, linkedin_url, reason, lead_id, qualified_at`), a `reason` with commas and quotes, and a lead without an email |
| `sponsorer_partnerorg.xlsx` | A partner organization's sponsor workbook. Sheets "Sponsorer 2025", "Kontakter" and the hidden "Nivåer". An empty first row, merged header cells, a formula (`=F5*12`) with its cached value, a 1900-system serial date (45730, 2025-03-14), postnummer and phone numbers stored as numbers (space and leading zero lost), a 12-digit organisation number shown in scientific notation, a name in NFD |
| `mac_1904.xlsx` | One sheet in the 1904 date system (old Excel for Mac): the same serial number means a different date |
| `dubbletter.csv` | Duplicates inside one file: by email (different case and spelling, conflicting phone and title), by organisation number (with and without the hyphen), by domain, an exact duplicate row, and a corporate group (two organisation numbers on one domain) |
| `trasig.csv` | Invalid emails, organisation numbers with a wrong check digit or the wrong shape, unparsable dates (`31/02/2025`, `igår`, `2025-13-01`, `14 mars`), a text amount, rows with too few and too many fields, an empty row |
| `tom.csv` | Headers only, no rows |
