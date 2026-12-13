# UI glossary: Swedish → English (#134)

Swedish is the product's primary language (R5); English is a complete second locale. Use these terms everywhere in `frontend/src/i18n/locales/en.json`, so one Swedish word is always the same English word. Keys are semantic and the same in both catalogues; `npm run ci` fails when one catalogue has a key the other lacks.

## Style

- **Plain British-neutral English** in sentence case: "Save changes", not "Save Changes". Dates are `en-GB` (12 Dec 2026), weeks start on Monday.
- **Address the user as "you"**, as the Swedish addresses "du". Short, direct, no exclamation marks.
- **Keep the product's names as they are**: Älgamo CRM, Attestro, Outlook, Microsoft 365, Fortnox, Spiris, OpenOutreach, LinkedIn, Google.
- **Swedish legal and official terms** keep the Swedish word in brackets the first time on a page where it matters: organisation number (organisationsnummer), personal identity number (personnummer), IMY (the Swedish data protection authority). In labels use just "Organisation number".
- **Never translate user data**: stage names, options and templates a user typed show as typed.
- The CRM never sends email (R1). Keep that visible in English: "Create draft", "Open in Outlook", never "Send" for something the CRM does.

## Terms

| Swedish | English |
| --- | --- |
| Företag | Companies (one: company) |
| Kund, kunder | Customer, customers |
| Kontaktperson, Kontaktpersoner | Contact, Contacts |
| Affär, Affärer | Deal, Deals |
| Offert, Offerter | Quote, Quotes |
| Pipeline, steg | Pipeline, stage |
| Uppföljning | Follow-ups |
| Följ upp idag | Follow up today |
| Följ upp | Follow up |
| Uppgift, Uppgifter | Task, Tasks |
| Anteckning | Note |
| Översikt | Overview |
| Arbetsyta | Workspace |
| Favoriter | Favourites |
| Dubbletter | Duplicates |
| Papperskorg | Trash |
| Inställningar | Settings |
| Organisation | Organisation |
| Medlem, medlemmar | Member, members |
| Ägare, Administratör, Medlem, Läsbehörighet | Owner, Admin, Member, Read-only |
| Inbjudan | Invitation |
| Historik | History |
| Tidslinje | Timeline |
| Granskningslogg | Audit log |
| Utkast | Draft |
| E-postmall | Email template |
| Skapa utkast | Create draft |
| Kontakta inte | Do not contact |
| Motprestationer | Benefits delivered (sponsorship: what the club gives the sponsor) |
| Sponsor, sponsorer | Sponsor, sponsors |
| Offert skickad | Quote sent |
| Möte bokat | Meeting booked |
| Vunnen / Förlorad | Won / Lost |
| Leadkälla | Lead source |
| Bransch | Industry |
| Ansvarig | Owner (of a record) |
| Arbetsdagar | Working days |
| Importera, Importhistorik | Import, Import history |
| Granska (import step) | Review |
| Mappning | Mapping |
| Ignorera | Ignore |
| Exportera | Export |
| Nyhetsbrev | Newsletter |
| Utskick | Mailing |
| Notiser | Notifications |
| Påminnelse | Reminder |
| Återställ | Restore |
| Ta bort | Delete (soft delete into the Trash), Remove (from a list) |
| Radera permanent | Delete permanently |
| Ångra | Undo |
| Spara | Save |
| Avbryt | Cancel |
| Stäng | Close |
| Laddar… | Loading… |
| Försök igen | Try again |
| idag, igår, imorgon | today, yesterday, tomorrow |
| personuppgifter | personal data |
| Registerutdrag | Data subject access report |
| Radering (GDPR) | Erasure |
| Personuppgiftsbiträdesavtal (PUB-avtal) | Data processing agreement (DPA) |
| Underbiträden | Sub-processors |
| Gallring | Retention clean-up |
| Säkerhet | Security |
| Tvåstegsverifiering | Two-step verification |
| Utseende | Appearance |
| Profil | Profile |
| Språk | Language |
| Standardspråk | Default language |

## System-defined values

The pipelines, stages and select options a template seeds in a new organization (Försäljning, Sponsring, Enkel, and the stages of a pipeline made from a template in Inställningar → Pipelines) carry a `system_key`, for example `stages.meeting_booked` or `options.company.status.lead`. The UI shows them through `systemValues.<system_key>` in `sv.json` and `en.json`, so "Möte bokat" reads "Meeting booked" for an English user. The stored name or label is the fallback.

- Renaming a stage, pipeline or option clears its key (a trigger, migration 0080): from then on it shows exactly as typed, in every language.
- Options and stages an admin adds, custom fields' options and organizations created before the key existed have no key. Nothing is matched by name.
- `tests/unit/test_system_values.py` checks that every key a template seeds has both translations, that the Swedish one is the stored text, and that `frontend/src/lib/systemValues.ts` lists it. A new template value needs its two translations there.
