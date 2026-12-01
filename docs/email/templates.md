# Email templates

Templates (#72) are reusable subject and body texts with variables. The CRM only renders
them into drafts; the person sends from their own mail client (R1). They belong to one
organization, keep field history (R4) and go to the Papperskorg when deleted (#21). The
settings page is #73.

## Variables

Single braces and language-neutral ASCII keys. The UI shows the Swedish or English label
from `GET /api/o/{slug}/email-templates/variables`.

| Key | Label |
| --- | --- |
| `{kontakt.fornamn}`, `{kontakt.efternamn}`, `{kontakt.namn}`, `{kontakt.titel}` | Kontakt – förnamn, efternamn, namn, titel |
| `{foretag.namn}` | Företag – namn (the contact's company) |
| `{affar.namn}` | Affär – namn (the selected deal) |
| `{avsandare.fornamn}`, `{avsandare.namn}` | The member creating the draft |
| `{organisation.namn}` | The organization's name |

- `{kontakt.fornamn|där}` renders "där" when the value is missing.
- Whitespace inside the braces is fine.
- `{{` and `}}` are literal braces.
- An unknown key blocks saving (422 `unknown_variable` with the closest key as
  `suggestion`). The preview lists unknown keys with their position.
- Other epics add variables with
  `crm.mail.templates.register_variable(key, label_sv, label_en, resolver)`. A resolver
  reads the already loaded `TemplateValues`; it never does I/O.

## Rendering

`crm.mail.templates.render_template(subject, body, values)` is the only renderer: the
frontend calls `POST /api/o/{slug}/email-templates/preview`.

- The subject is one line of plain text.
- The HTML body escapes every value and the template text, makes paragraphs of
  blank-line-separated blocks, turns single newlines into `<br>` and links `https://` URLs.
- `text_to_html` does the same for bodies the user edited (#74).
- Missing values render empty (or the fallback) and are listed in `missing`.

## API

`/api/o/{slug}/email-templates`:

- list (`purpose`, `language`, `include_deleted`), create, get;
- `PATCH` with `expected_updated_at`: a stale save gets 409 `stale_write` with
  `updated_by_name`;
- delete (soft), `restore`, `duplicate`, and `history` (the timeline entries).

Making a template the default clears the previous default for the same purpose, attempt
number and language; the database allows only one. Read-only members can read and
preview; writing needs the record permissions (#16).
