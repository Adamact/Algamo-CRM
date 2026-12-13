# Seeding

`crm db-seed` fills a database with deterministic, clearly fictional data for development, demos, the staging instance and isolation tests. The repository is public: **seed data is fictional only** (R2).

```bash
uv run crm db-seed --reset             # empty all tables, then seed (size small, seed 42)
uv run crm db-seed --size medium       # more data for later seeders (companies, people)
uv run crm db-seed --seed 7            # other ids and generated values
```

- `--reset` truncates every table except `schema_migrations` (`TRUNCATE … RESTART IDENTITY CASCADE`). It is the one place hard deletes are acceptable, because production is refused.
- Without `--reset` a second run changes nothing (rows are inserted with `on conflict do nothing`).
- The run is one transaction as the schema owner (`MIGRATION_DATABASE_URL`): a failing seeder or a failed cross-org check leaves the database unchanged.
- At the end it prints the seeded login emails per organization.

## Safety

The command exits non-zero **before opening any connection** when:

- `APP_ENV=production`,
- the database name in `MIGRATION_DATABASE_URL` equals `PRODUCTION_DB_NAME` (default `crm`),
- `APP_ENV=staging` and `SEED_USER_PASSWORD` is not set.

## Seeded users

Size `small`, any seed. Ids derive from `--seed`; names, emails and roles are fixed so docs and tests can rely on them.

| Organization | User | Email | Role |
|:--|:--|:--|:--|
| Demo Programvara AB | Åsa Öhman | `asa.ohman@demo-programvara.example` | owner |
| Demo Programvara AB | Jörgen Älvström | `jorgen.alvstrom@demo-programvara.example` | admin |
| Exempel Bygg & Service AB | Märta Ekström | `marta.ekstrom@exempel-bygg.example` | owner |
| Demo Partnerförening | Björn Sjöström | `bjorn.sjostrom@demo-partner.test` | owner |
| Demo Partnerförening | Linnea Åberg | `linnea.aberg@demo-partner.test` | admin |
| Demo Partnerförening | Jörgen Älvström | `jorgen.alvstrom@demo-programvara.example` | member |
| Demo Partnerförening | Göran Hägglund | `goran.hagglund@demo-partner.test` | member |
| Demo Partnerförening | Karin Söderberg | `karin.soderberg@demo-partner.test` | member |
| Demo Partnerförening | Måns Lövgren | `mans.lovgren@demo-partner.test` | read_only |
| Demo Partnerförening | Sara Nordström | `sara.nordstrom@demo-partner.test` | former member |
| Demo Partnerförening | Örjan Bäckman | `orjan.backman@demo-partner.test` | former member (was admin) |

- **Jörgen Älvström** is an active member of two organizations: the case most likely to leak data between organizations (R3). Use him to check isolation.
- **Sara Nordström** and **Örjan Bäckman** are active users whose only membership was deactivated last season (handover scenarios). They can still sign in and land on `/no-organization` (`can_sign_in` checks only the user account, see [architecture/multi-tenancy.md](architecture/multi-tenancy.md#requests-and-transactions)).

**Password:** `SEED_USER_PASSWORD`. In `development` and `test` an empty value falls back to the dev password `fiktiv-demo-inloggning`; staging must set its own. With `ENABLE_TEST_LOGIN=true` the login page's test login needs only the email.

**Mail:** the seeder `email_activity` gives the first owner (or admin) of each organization a fictional Outlook mailbox, linked with the default share level, and four contacts an outreach each, answered by a reply, an out-of-office reply, a bounce or nothing, plus one prepared draft. No real mailbox is involved; see [email/visibility.md](email/visibility.md).

With `MAIL_PROVIDER_MODE=fake` and `TOKEN_ENCRYPTION_KEYS` set, each seeded mailbox also gets encrypted fake tokens (#346), so "Skapa utkast i Outlook", the folder list and the sync work at once with the fake provider. A re-run keeps the stored tokens. Without keys, or with the real provider, the mailboxes get no tokens and ask for "Anslut igen". Production is never seeded.

**Deals:** every stage of every pipeline has at least one deal, won and lost included, so no kanban column or stage filter is empty; the rest are spread at random (`deals`, #260).

**Papperskorg:** the seeder `trash` (#260) adds its own fictional records to each organization and deletes them as the first member who may delete records, so that member is both "Raderad av" and the actor on the timeline (source `seed`). Other seeders' rows are never deleted.

- A company with a contact, a deal and a task, all four in the Papperskorg. Restoring the contact asks to restore the company too.
- A contact at a seeded company, in the Papperskorg.
- A deal at a seeded company that names that contact. It was deleted and restored, so its timeline shows created, deleted and restored, and its contact shows as "(raderad)".

**Uppföljning:** the seeder `follow_ups` (#100) builds every follow-up state in each organization through the engine and the action services, so the queue, the badges, Översikt and the timelines all have something to show, with history and audit rows from `System (seed)`. The seed's **today** is the first working day on or after the base date (Friday 2 January 2026); the clock is frozen there while the scenarios are built:

- a sequence crossing Julafton and Nyårsafton (outreach 19 December, first follow-up done, the second due after the holidays);
- one follow-up two working days overdue, one due today and three upcoming;
- a final review (every attempt used), and an out-of-office reply and a bounce marking open follow-ups;
- a snoozed and a skipped follow-up;
- a reply closing a sequence, and a colleague's reply at the same company closing another contact's sequence (company scope);
- a manual reminder on a deal, for no contact, and a manual outreach recorded and then voided;
- tasks due today and overdue, one linked to a company in the Papperskorg;
- a read and an unread notification, besides those the engine sends;
- every lead source of the organization on at least one company, so Per källa has a row for each;
- in Demo Partnerförening, open items still owned by a deactivated member ("Utan aktiv ansvarig").

`--size large` adds 2 000 open manual follow-ups and 5 000 deals per organization (plain inserts) for the performance checks of #90, #97 and #98. A second run without `--reset` skips an organization that already has the seeder's outreach (subject `Demo: …`).

## Adding a seeder

A later epic adds a module under `src/crm/seed/seeders/` and appends it to `SEEDERS` in `seeders/__init__.py`:

```python
from crm.seed.runner import SeedContext, Seeder


async def run(ctx: SeedContext) -> None:
    for org_key, org_id in ctx.ids["organization"].items():
        await ctx.set_org(org_id)  # FORCE row-level security binds the owner too
        for n in range(ctx.size.companies_per_org):
            name = company_name(ctx.faker.random)
            ...


SEEDER = Seeder(name="companies", depends_on=("orgs_and_members",), run=run)
```

- Seeders run in `depends_on` order; an unknown dependency or a cycle is an error.
- `ctx` has the owner connection, a Faker (`sv_SE`) seeded with `--seed` (`ctx.faker.random` for the fictional generators), the size profile, the fixed base date `2026-01-01` (`ctx.base_date`, never "now"), `ctx.stable_id(kind, key)` for ids that are the same on every run, and `ctx.ids` with the ids earlier seeders created.
- Write through domain services where they exist, so history and audit rows (R4) carry the actor `system:seed` ("System (seed)"). Until the history trigger exists (#18) seeders insert directly.
- Never use the global `random` module: output must be identical for the same `--seed` (an integration test compares a hash of the export).

### Size profiles

| Size | Companies per org | People per org | For |
|:--|:--|:--|:--|
| `small` | 20 | 60 | CI, local development |
| `medium` | 300 | 1 200 | staging, demos |
| `large` | 5 000 | 20 000 | table-view performance work; also 2 000 follow-ups and 5 000 deals |

## Cross-organization check

Every run ends with `verify_cross_org()` (`src/crm/seed/verify.py`): for each foreign key between two tables that both have `organization_id`, it counts rows whose parent belongs to another organization. Tables are found through the catalog, so new tables are checked automatically. Because FORCE row-level security also binds the owner, it runs once per organization (and once without one for tables without RLS). Any mismatch fails the seed and rolls it back.

## Fictional-data rules

The library `src/crm/fictional/` is shared by seeders and test factories (`tests/factories`). Every generator takes a `random.Random`.

| Data | Rule | Helpers |
|:--|:--|:--|
| Person names | Swedish names; at least 30 % contain å, ä or ö | `person_name`, `has_swedish_letter` |
| Emails | ASCII local part (å/ä → a, ö → o, é → e); only reserved domains: `*.example`, `*.test`, `*.invalid`, `example.com/.org/.net` | `email_for`, `transliterate`, `is_reserved_domain` |
| Phone numbers | Only PTS's series for fiction: 070-174 06 05–99, 08-465 004 00–99, 031-390 06 00–99, 040-628 04 00–99, 0980-31 92 00–99 | `fiction_phone`, `is_fiction_phone`, `FICTION_PHONE_RANGES` |
| Organisationsnummer | `NNNNNN-NNNN` with a deliberately invalid Luhn check digit | `fictional_orgnr`, `is_valid_orgnr_luhn` |
| Company names | "Demo …", "Exempel …", "Test …", "Fiktiva …"; never real names | `company_name`, `company_domain` |

The R2 guardrail (`scripts/guardrails/r2_data.py`) uses the same `is_fiction_phone`, so seeds, fixtures and the CI check agree.
