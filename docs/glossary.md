# Glossary: Swedish UI terms and English code terms

The UI is Swedish and the code is English ([R5](hard-rules.md#r5-swedish-ui-english-code)). This table is the single mapping between them. Use the code term in identifiers, tables, endpoints and catalog keys, and the Swedish term in the catalog values (`frontend/src/i18n/locales/sv.json`).

| Swedish (UI) | English (code) | Notes |
|:--|:--|:--|
| Företag | `company` | Catalog `nav.companies`. Plural in Swedish is also "företag". |
| Kontaktperson / Kontaktpersoner | `person` | Catalog `nav.people`. |
| Affär / Affärer | `deal` | Catalog `nav.deals`. |
| Uppföljning | `follow_up` | Catalog `nav.followUps`. |
| Offert skickad | deal stage `quote_sent` | A deal stage (R7). A sent quote moves its deal there. |
| Offert | quote (`quotes`) | A quote on a deal: number `OFF-ÅÅÅÅ-NNNN`, amount, tier, validity (#119). |
| Offertnivå | quote tier (`quote_tiers`) | A standard offering a quote copies defaults from, e.g. Kontroll 100 (#119). |
| Organisation | `organization` | A tenant. Every business table carries `organization_id`. |
| Partnerorganisation | `organization` | No separate type: a partner organization is an organization. |
| Sponsorpaket | `sponsorship_package` | Org-configurable lookup table, not a Postgres enum. |
| Inställningar | `settings` | Catalog `nav.settings`. |
| Papperskorg | `trash` | Soft-deleted records that can be restored. |
| Ansvarig | `owner` | The member responsible for a record. |
| Granskningslogg | `audit_log` | Append-only log of every mutating request. |
| Historik | `history` | Field-level change history shown in a record timeline. |
| Favoriter | `favorites` | Catalog `nav.favorites`. |
| Arbetsyta | `workspace` | Catalog `nav.workspace`. |
| Sök | `search` | Catalog `nav.search`. |
| Felkod | `request_id` | Shown as "Felkod: …" so a user can quote it; the same id is in the logs. |
| Nyhetsbrev | `newsletter` | The only marketing channel (`marketing_consents.channel`). |
| Samtycke (nyhetsbrev) | `marketing_consent` | Proof that an address may get the newsletter: double opt-in or existing customer (#138). |
| Spärrlista | `marketing_suppressions` | Keyed hashes of addresses that must never get marketing (#138). Not the GDPR suppression list of #116. |

## Formats

Swedish formats come from `frontend/src/lib/format.ts` (locale `sv-SE`, time zone `Europe/Stockholm`):

| Helper | Example |
|:--|:--|
| `formatMoney(990)` | `990 kr` |
| `formatMoney('1234.5')` | `1 234,50 kr` |
| `formatCount(1234)` | `1 234` |
| `formatDate(...)` | `2026-11-30` |
| `formatDateTime(...)` | `2026-11-30 14:05` |
| `formatRelative(...)` | `idag`, `igår`, `imorgon`, `för 3 dagar sedan`, `om 2 dagar` |

The separators in numbers and before `kr` are non-breaking spaces (U+00A0), as produced by `Intl.NumberFormat('sv-SE')`.

## Adding UI text

1. Add the key to `frontend/src/i18n/locales/sv.json` under the right namespace (`common`, `nav`, `auth`, `errors`, `commandMenu`, `settings`, or a new one for a new area). Keys are English camelCase; error keys match the API error code.
2. Use it with `t('namespace.key')`. Keys are typed, so a misspelled key fails `npm run typecheck`.
3. Plurals use i18next suffixes: `personCount_one` / `personCount_other`, called as `t('common.personCount', { count })`.
4. If the key is not used in the source yet, list it in `frontend/scripts/i18n-unused-ignore.txt`; otherwise `npm run check-i18n` fails.
5. Add the same key to `frontend/src/i18n/locales/en.json` in English, with the same `{{placeholders}}` and tags, using the terms in [i18n-glossary.md](i18n-glossary.md). `npm run check-i18n` fails when the two catalogues differ (#134).
6. Dates, numbers and money shown to the user: use `formatDate`, `formatMoney`, … in `frontend/src/lib/format.ts`, or `intlLocale()` from `@/i18n/locale`, never a hard-coded `'sv-SE'`. `'sv-SE'` stays only where the value must be Swedish or ISO whatever the language (a `YYYY-MM-DD` key, case mapping, the amount input).

Hard-coded JSX text and user-facing attributes (`aria-label`, `title`, `placeholder`, `alt`, `label`) fail `npm run lint`. API errors are codes; `errorMessage()` in `frontend/src/lib/errors.ts` turns them into Swedish text.
