# Leads from OpenOutreach (#274)

[OpenOutreach](https://github.com/eracle/OpenOutreach) (Apache-2.0) is a self-hosted AI agent. You describe the product and the target market; it finds matching people through a data provider, qualifies each one against that description, and writes down why each one fits.

The CRM uses only its **finding** part, as a CSV file loaded through the import wizard. Its sending part breaks hard rule R1 ([hard-rules.md](../hard-rules.md)): the CRM never sends email, and a human presses Send.

## Never run these

| Command | Why |
| --- | --- |
| `openoutreach send` | Emails the leads from the member's mailbox (R1). |
| `openoutreach run` | Runs the whole agent, sending included (R1). |
| `openoutreach` with no subcommand | Starts the same full run (R1). |

Outreach to a lead found here goes through the CRM's compose dialog: the member writes and sends from Outlook, and send detection (#81) logs the email and starts the follow-up.

## Setup, once per member

OpenOutreach runs on the member's own machine, never on the CRM server or in its worker.

1. Install it as its README describes.
2. `openoutreach init`, then answer:
   - the product description and the target market;
   - country: **Sweden**. OpenOutreach then contributes nothing to its maintainer's shared contacts pool (Legal Notice §6). Never patch that rule out;
   - newsletter: **no** (the EU default);
   - the data provider. Write down which one, what a credit costs, and whether its terms allow keeping its results in a CRM (see [Data protection](#data-protection)).
3. Once per organization, an admin adds the option **OpenOutreach** to the company field Leadkälla, under Inställningar → Fält och taggar, so the funnel widgets on Översikt (#98) can count these leads on their own.

## Finding leads

These two commands only find and write a file:

```sh
openoutreach find 20 > leads.csv          # names, titles, companies, profiles
openoutreach find 20 emails > leads.csv   # plus verified work addresses, one credit each
```

Try `find 10` first: it is free, and shows how well the provider covers Swedish companies.

The file has a fixed English header:

| Column | In the CRM |
| --- | --- |
| `email` | Kontaktperson → E-post (empty without `emails`) |
| `first_name`, `last_name` | Kontaktperson → Förnamn, Efternamn |
| `company` | Företag → Namn (matched to existing companies, or created) |
| `title` | Kontaktperson → Roll |
| `website` | Företag → Webbplats |
| `linkedin_url` | Kontaktperson → LinkedIn |
| `reason` | Lägg i anteckning: a note on the contact, why the lead fits, written by the model |
| `lead_id`, `qualified_at` | Ignorera: OpenOutreach's own id and time |

`reason` is the model's argument for the operator. Read it, then write your own email; never paste it to the prospect.

## Importing

1. Importera → upload `leads.csv` as **Kontaktpersoner med företag**. The wizard maps every column as in the table above with no manual change.
2. Optionally save the mapping as **OpenOutreach** (Spara mappning, #66): the next file is then recognized by its header.
3. In Granska, choose **Leadkälla för nya företag: OpenOutreach**. Companies the import creates get that Leadkälla, unless a column sets one; existing companies keep theirs.
4. Check the plan: duplicates and matches (#59), and rows refused because the address is on Kontakta inte or erased under GDPR (#112). Then Starta import.

Every created record names the file and row in its history, and the whole import can be undone from Importhistorik (#61).

## Data protection

- **What leaves the EU (R6).** Only what the member types into `openoutreach init`, the product description and the target market, goes to OpenOutreach's model and data provider. No CRM data leaves: the CRM never calls OpenOutreach.
- **The shared contacts pool.** OpenOutreach shares found contacts with a central store run by its maintainer, but not for operators in the EU/EEA. Onboarding with country Sweden keeps it off.
- **People found by the tool.** This is personal data not collected from the person, so GDPR Art. 14 applies: tell the person where their details came from, at the latest in the first contact and within a month. The import keeps the source on every record (its history names the file), and addresses on Kontakta inte or erased under GDPR are refused.
- **The data provider.** It is chosen at onboarding through an affiliate link. Record which one is used and whether its terms allow storing its results in a CRM. If they do not, do not import.

The fixture `tests/fixtures/import/openoutreach_leads.csv` is a fictional file in this format (R2: reserved domains only), used by the mapping test.
