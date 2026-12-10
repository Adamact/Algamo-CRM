# Kunder conventions

Companies (Företag), contact persons (Kontaktpersoner), deals (Affärer) and what hangs off them all follow these conventions. They build on the tenancy foundation ([multi-tenancy.md](multi-tenancy.md), [history-and-audit.md](history-and-audit.md)). The shared pieces live in `src/crm/kunder/` (#35). Every Kunder issue links here.

The object is called **Företag**, not Kund: in a partner organization the records are sponsors or partners, not customers.

## Tables

- **Shape.** Start from [org-table-template.sql](org-table-template.sql). Every table has:
  - `id uuid primary key default gen_random_uuid()` and `organization_id uuid not null` (FK to organizations);
  - the audit columns `created_at`, `created_by_user_id`, `updated_at`, `updated_by_user_id`;
  - soft delete: `deleted_at`, `deleted_by_user_id`;
  - an index starting with `organization_id`;
  - `unique (organization_id, id)`, so other tables can reference the table with composite FKs.
- **RLS (R3).** `select crm_enable_org_rls('<table>')` enables and forces RLS and adds the org policy. Queries still filter `organization_id = %s` explicitly. `crm_app` is not a superuser and has no BYPASSRLS.
- **Composite FKs.** Every FK between business tables is `(organization_id, x_id) references x (organization_id, id)`, so a row can never point at another organization's row. Owner columns use `crm_add_owner_column` ([multi-tenancy.md](multi-tenancy.md#record-owner-ansvarig)).
- **History (R4).** `select crm_track_history('<table>', '<entity_type>', array['position', …])` on every table, including junction and settings tables. Exclude `position` and derived columns. The helper also blocks hard `DELETE`. Only the GDPR erasure path (#116) may hard-delete, and it is audited.
- **Uniqueness.** Business-unique keys are partial unique indexes `where deleted_at is null`. A service that must also catch soft-deleted duplicates looks for them explicitly and offers a restore (#42).
- **Names** use `collate "sv-SE-x-icu"`, so Å, Ä and Ö sort after Z.
- **Search.** `pg_trgm` and `unaccent` are installed. Use the IMMUTABLE `f_unaccent(text)` in index expressions and queries, so `malmo` finds Malmö:
  `create index … using gin (f_unaccent(lower(name)) gin_trgm_ops)`.
- **Migrations** are numbered files in `migrations/`. The number is taken when the change lands: rename an unlanded file if another branch landed the number first, and never edit an applied migration.

## SQL and API

- psycopg3 with parameters only. Identifiers (column names from the registry) go through `psycopg.sql.Identifier`, never string formatting.
- Routers come from `org_router()` and endpoints from `org_endpoint(...)` under `/api/o/{org_slug}/…`, each with an isolation fixture (#20). Bodies are pydantic models; unknown fields such as a client-supplied `organization_id` are ignored.
- Errors are `{"error": {"code", …details}}`; the frontend maps codes to Swedish texts (`frontend/src/lib/errors.ts`).
- Writes need `records.write`, deletes `records.delete`, settings `org.settings.update`. A Läsare gets 403 on every mutation, and the audit middleware logs every mutating request.
- **Soft delete** never cascades. Deleting a company leaves its contacts, deals and notes as they are, and links to it render as a chip with "(borttaget)". The registry's `parent_refs` drive the restore-parent prompt (#21): person → company; deal → company and contact.

## Entity types

| Code     | Table       | Labels (sv)                      | Route                       |
|----------|-------------|----------------------------------|-----------------------------|
| `company`| `companies` | Företag / företaget              | `/o/:orgSlug/companies/:id` |
| `person` | `people`    | Kontaktperson / kontaktpersonen  | `/o/:orgSlug/people/:id` |
| `deal`   | `deals`     | Affär / affären                  | `/o/:orgSlug/deals/:id`   |

Routes follow the app shell's English paths (#9); the labels are Swedish. Child types (company tags, contact emails, …) are registered by their issues.

## Field metadata (registry)

`FieldSpec` in `crm.entities.registry` describes each field for the timeline and Papperskorg and, through `GET /api/o/{slug}/meta/{entity_type}`, for tables (#38), editors and record pages (#39) and the import mapping. Fields:

- `type` and `label_key`;
- fixed `options`, or `org_options=OrgOptions(object_type, field_key)`;
- `sortable`, `filterable`, `editable`, `editor`, `default_visible`, `width` and `group` (a catalogue key);
- `sql_expr`, a `psycopg.sql` composable that defaults to the column; it is never a string.

Another epic adds a read-only computed column (e.g. Nästa uppföljning) with `REGISTRY.add_field(entity_type, name, FieldSpec(..., computed=True, sql_expr=...))`, without editing Kunder files.

## Select options (`field_options`)

Each organization has its own option lists per object type and field:

- `value`: stable snake_case that never changes;
- `label`: org data in the org's default locale;
- `color` and `position`;
- `is_default`, `is_system` (cannot be deactivated) and `is_active`.

`crm.kunder.options` provides `get_options` (cached per transaction), `assert_active_option` (422 `invalid_option`) and `seed_options` (idempotent by value: renamed or deactivated options are left alone). `GET /api/o/{slug}/field-options?object_type=&field_key=` serves them to every member. The timeline shows an option's current label and falls back to the stored value.

Admins edit options, pipelines and tags in Inställningar (#46): `crm.kunder.options_admin` (labels, colors, order, default, deactivate; `value` never changes, system options stay active, the default must be active), `crm.kunder.pipelines_admin` (pipelines from a template, stages, reorder; every pipeline keeps an open, a won and a lost stage, and removing a stage or pipeline moves its deals with the stage rules through `deals.relocate_stage_deals`) and `crm.kunder.tags_admin` (rename, recolor, soft delete that keeps the links, merge). Every mutation needs `org.settings.update`. The settings page "Fält och taggar" takes extra sections per object tab through `registerFieldSettingsSection` (`frontend/src/features/settings/fields/fieldSettingsSlots.ts`), which custom fields (#47) use.

## Tags and junction tables

`tags` (name unique per organization, case-insensitive) is served by `GET|POST /api/o/{slug}/tags`. POST returns the existing tag when the name is taken; this backs the "Skapa tagg" item in pickers.

Junction tables (`company_tags`, …) follow the shape in `crm/kunder/tags.py`:

- standard columns;
- composite FKs to both sides;
- a partial unique index on the pair.

`set_link(..., present=False)` soft-deletes the link and `present=True` restores the latest removed row before inserting a new one. Nothing is hard-deleted, and both events reach the parent's history.

## Child events on the parent

`register_child_timeline_source(child_entity_type, parent_entity_type, parent_column, describe)` shows a child's created, deleted and restored events on its parent's timeline as items of kind `child`. `describe(conn, event)` returns `Description(message_key, params)`. The frontend renders `t(message_key, {name, ...params})`, e.g. "Anna lade till taggen Grossist". List new message keys in `frontend/src/components/timeline/childEventKeys.ts`. Used for tags, contact emails (#36), sponsorship contributions (#49) and return obligations (#50).

## Per-field edit conflicts

Inline edits use `update_fields(conn, ctx, table, id, [FieldChange(field, expected, new)])`. It locks the row and compares only the changed fields with what the user saw. Two members editing different fields both succeed. Editing the same field raises 409 `record_conflict` with `{field, current_value, changed_by}`, shown as "Posten har ändrats av {namn}. Ladda om för att se de senaste ändringarna." Full-form saves keep using `expected_updated_at`.

## Templates and seeding

Each organization starts from a template chosen at creation (#28, "Mall för CRM"):

- `sales_b2b`: Försäljning (Älgamo);
- `sponsorship`: Sponsring;
- `empty`: Enkel.

Object issues add their parts (options, pipelines, packages) with `register_template_part(template, part)`; a part must be idempotent. New organizations are seeded in the creation transaction. For existing ones, an operator runs `crm kunder-seed --org <slug> --template <t>`; slugs are passed as arguments and never committed (R2). Parts run as the `system` actor, so seeded rows have history.

The dev seed (`crm db-seed`, seeder `kunder_defaults`) applies `sales_b2b` to Demo Programvara AB, `sponsorship` to Demo Partnerförening and `empty` to Exempel Bygg & Service AB. Fictional data comes from `crm.fictional`: Swedish names with å/ä/ö, `.test` and `example.*` domains only, and phone numbers from PTS's series for fiction.

## Notes and related events (#40)

- `notes` holds the ProseMirror JSON body and `body_text`; `note_links` links a note to
  exactly one company, contact or deal per row (composite org FKs). Unlinking soft-deletes
  the link row and linking again restores it.
- The server sanitizes every body (`crm.kunder.prosemirror`: an allowlist of nodes and
  marks, http/https/mailto links only) and extracts `body_text` itself; a client value is
  ignored. The frontend renders notes with a read-only Tiptap editor, never as HTML.
- Autosaves send `expected_updated_at`; a stale one gets 409 `note_conflict` with the name
  of who saved in between. History merges the autosaves within ten minutes (#22).
- Timeline sources: `note` (notes linked to the record) and `related` (events of a
  company's contacts and deals, and of a contact's deals; capped at the 500 most recently
  changed related records). `GET …/timeline/{entity}/{id}?kinds=history,note` filters by
  kind; the frontend's chips come from `registerTimelineChip`.

## Saved views and favorites (#43)

- `saved_views` stores a versioned config (`crm.kunder.view_config`, twin
  `frontend/src/features/views/viewConfig.ts`): search, #38 filters, sorts and columns.
  Configs are validated against the registry on save (400 otherwise). The frontend drops
  stale fields with a notice when it loads a view.
- Shared views (`organization`) are edited by their owner (with `records.write`) or an
  admin; private views exist only for their owner. Seeded views (`Alla …` system views and
  `Mina …` with the `Ansvarig är jag` filter) have no owner, so admins edit them. System
  views cannot be renamed, made private or deleted.
- `favorites` are per-user stars on records and views. The sidebar list is one query: a
  `union all` over the target tables, each filtered on the organization and live rows, so
  favorites of deleted targets are hidden and come back in place when restored. Positions
  are fractional keys.
- `EntityType.private_rows` makes the generic timeline answer 404 for rows that belong to
  another user (private views, favorites).
- RecordTable: the URL's `view` (else the last used view in localStorage, else the system
  view) is the base state; `q`, `f`, `s` and `c` in the URL hold only what differs from
  it, which is what the dirty badge shows.

## Tasks (#41)

- `tasks` (ownable through `assignee_user_id`, label Ansvarig) and `task_links`, which
  work like `note_links`. Completing sets `status = 'done'`, `completed_at` and
  `completed_by_user_id`; reopening clears them (a check constraint keeps them in step).
- `Ownable.handover_condition` limits what the Överlämning (#31) moves: for tasks
  `status <> 'done'`, so done tasks stay with whoever did them.
- Other epics read tasks only through `crm.kunder.tasks.list_open_tasks`, and subscribe to
  the domain events in `crm.kunder.events` (#94), which run in the changing transaction:
  `on_task_assigned` (`TaskAssigned`: someone made another member the assignee, on create
  or by reassigning; never when a member assigns a task to themself) and
  `on_task_completed` (`TaskCompleted`: the status became done). The Överlämning moves
  tasks through the ownership registry and emits neither.
- `GET /tasks?done_days=30` keeps only the done tasks completed in the last 30 days; the
  Uppgifter page uses it for its collapsed Klara group.
- `task_due_bucket(task, today)` with `local_date(now, org zone)` gives overdue, today,
  upcoming or no_date.
- Timeline source `task` (#95): a task's events on every linked record, read at read time
  from the task's own history (`record_events`) through the record's live `task_links`,
  never copied per record. The events are created, completed, reopened, due date changed
  or removed, reassigned, deleted, restored, and `linked` ("Uppgiften kopplades hit", when
  the link came after the task, not in the transaction that created it). A record sees
  the events from its link time on, not the earlier ones. The chip `Uppgifter` filters them.
- Följ upp idag (#95) shows open tasks due today or before in its Uppgifter section,
  through `list_open_tasks` and `present` (see docs/architecture/follow-up-engine.md).
- Frontend: the Uppgifter record tab, `/o/:orgSlug/uppgifter` (tabs Mina uppgifter and
  Alla; groups Försenade, I dag, Kommande, Utan datum and Klara), one `TaskDialogHost` in
  the app shell, opened by the tab, the page and ⌘K (prefilled with the open record page).
  Its Förfallodatum warns on a non-working day of the organization's calendar
  (`NonWorkingDayWarning`, `GET /calendar/days`) without blocking the date.

## Deals kanban (#45)

- `GET /deals/board?pipeline_id=&search=&filters=&show_closed=` returns the pipeline (the default one, else the first; `null` without any) and one column per stage: `count`, `annualized_minor` (the sum of `annualized_amount` in the pipeline currency), `other_currency` (deals left out of that sum) and the first 100 cards by `position`. Won and lost columns count only deals closed in the last 90 days, and send cards only with `show_closed`. `GET /deals/board/columns/{stage_id}?cursor=` pages one column (`Visa fler`).
- Moves use `POST /deals/{id}/move` (#37) with the neighbours `after_id` / `before_id`. A reorder within a column writes no history (position is excluded). When a key grows past 50 characters, the stage's keys are rewritten evenly.
- Search, filters and saved views are shared with the table: a view stores `layout` (`table` | `kanban`), `pipeline_id` and `show_closed`, and the URL overrides them with `layout`, `pipeline` and `closed`.
- Extra card fields per pipeline kind: `registerCardField('sponsorship', Field)` in `frontend/src/features/kanban/cardFields.ts`.

## Global search in ⌘K (#51)

- `GET /search?q=` returns up to five companies, contacts and deals, each with subtitle parts (Ort · Status, Företag · Roll, Steg · Värde). `GET /search/resolve?ids=` resolves the ids of Senast besökta. Those ids live in localStorage per user and organization (`frontend/src/lib/recentRecords.ts`); foreign or deleted ids simply do not resolve.
- Under row-level security a `LIKE` cannot use an index (the operator is not leakproof), so the search scans the organization's rows. To keep that cheap, `companies`, `people` and `deals` carry a stored, generated `search_vector` (migration 0034): the parts folded with `f_unaccent(lower(…))` and joined with `chr(31)`, name first. `crm_track_history` always excludes `search_vector` from history. Measured locally with 5 000 companies and 15 000 contacts: p95 about 40 ms per request.
- Matching: Företag on name, domain, Ort and org.nr digits; Kontaktpersoner on name, phone digits (a leading 0 also matches +46) and email addresses; Affärer on name and the company's name. Ranking: exact name, then name prefix, then trigram similarity, then most recently updated.
- Record commands: the record page publishes the open record (`setCommandRecord`) for `object` commands (Kopiera länk, Ny anteckning, favoriter). `requestRecordAction('newNote')` opens the notes tab with a new note.

## Sponsorship (#49)

- `sponsorship_packages` (Sponsorpaket) per organization: ordered, can be deactivated (a deactivated package stays on its deals, shown as "(inaktiv)", and cannot be chosen again), and soft-deleted only while no deal uses it. The `sponsorship` template seeds Guld, Silver, Brons and Supporter. `default_obligations` is the list #50 copies onto deals.
- `deals.sponsorship_package_id` and `deals.season` (`2026/27`, consecutive years, checked in the database and the service) apply to deals in a pipeline of kind `sponsorship` only. `crm.kunder.sponsorship.check_deal_values` runs on every deal create and edit.
- `deal_contributions` (Bidrag: Pengar, Produkter, Tjänster, Rabatt; Utlovat or Mottaget). While a deal has live contributions, its amount is their sum, one-time, recalculated in the same transaction (`recalculate_deal_amount`). Each recalculation is an ordinary, historized deal change, and a direct amount edit is refused with 422 `from_contributions`. Contribution events appear on the deal's timeline as child events (`kunder.child.contribution*.<type>`).
- The UI shows the Sponsring tab only on sponsorship deals (`RecordTab.isVisible`), and the Sponsorpaket settings section only with a sponsorship pipeline (`SettingsSection.isVisible`). Paket and Säsong are a kanban card field for sponsorship pipelines.

## Motprestationer (#50)

- `sponsor_obligations`: what an organization owes a sponsor deal (type, description, deadline, status, evidence link (https only), notes). Ansvarig is an owner column (`responsible_user_id`, `crm_add_owner_column`), so a handover moves a leaving member's open obligations (`handover_condition`: planned or in progress). Only on deals in a sponsorship pipeline.
- Levererad carries `delivered_at` (today, org time zone, unless given; a check constraint keeps the two in step). "Skapa från paket" copies the deal's package's `default_obligations` once per deal (a partial unique index on `(deal_id, source_package_item_id)`).
- Listed through the generic record list (`records/sponsor_obligation`; company and season are computed through the deal), edited inline through `PATCH /obligations/{id}` (frontend `InlineEntity`), and in bulk (Byt ansvarig, Ändra status; the bulk owner action uses the entity's registered owner column).
- History: child events on the deal and, through `parent_sql`, on the deal's company. `register_child_timeline_source(..., fields=("status",))` adds status changes to created/deleted/restored.
- The user filter operator `no_active` (empty or inactive Ansvarig) serves the quick filter "Utan aktiv ansvarig".

## Custom fields (#47)

- `custom_field_definitions` per organization and object (company, person, deal), and `custom_fields jsonb` on the three tables. An organization's fields never become columns of the shared schema (R3).
  - `key` is ASCII snake_case from the label at creation and never changes. The type never changes either.
  - At most 30 active fields per object.
  - Deactivating hides a field everywhere and keeps its values. Definitions are never deleted.
  - A select field's options are `field_options` rows with `field_key = 'custom.<key>'`.
- `crm.kunder.custom_fields.org_entity(conn, ctx, entity_type)` adds the active definitions to the registry entity as `cf_<key>` fields. Each carries a literal `label` (org data), `help_text`, `custom_key` and `visible_when`, with SQL built from the validated key. The list query, filters, sorts, saved views, the kanban and `GET /meta/{entity}` all use it.
- Values come in as inline changes of `cf_<key>` fields, or as `custom_fields: {key: value}` on create and full-form saves. Each key is validated (unknown or inactive keys are refused, a `user` must be able to own records, `money` is stored in öre) and written on its own (`jsonb_set`, with its own expected value). Two users editing different custom fields never conflict. `is_required` applies on create and whenever the field is edited.
- History: the history trigger expands `custom_fields` per key (`custom_fields.<key>`). `GET /meta/entities` names every definition, including inactive ones, under `fields.custom_fields.custom`, so the timeline shows `{label}: gammalt → nytt`.
- Field templates: `register_field_template(name, FieldTemplate(object_type, fields))` in `crm.kunder.field_templates`, applied with `crm apply-field-template --org <slug> --template <name>`. It runs as the system actor, is idempotent and writes one audit entry. A fictional `example` template lives in `tests/fixtures/field_template_example.py`.
- The Attestro profile (#48) is the template `attestro` in `crm.kunder.field_templates.attestro`: Fakturor/mån, Bokföringssystem, Annat bokföringssystem (shown for Annat) and Uppskattad nivå. Its tier thresholds are defined only there. They reach the frontend as the field `hint` on `cf_estimated_tier`, so only organizations with the template see them. `suggest_attestro_tier` and `frontend/src/lib/attestroTier.ts` share the test vectors in `tests/fixtures/attestro_tier_cases.json`. The suggestion chip never sets the field by itself: Använd is an ordinary edit. Apply the template with `crm apply-field-template --org <slug> --template attestro`.
- Not yet: editing a custom select's options in the #46 option editor (they are set when the field is created, and more can be added later), and filtering a multi-select field.

## Dubbletter (#63)

The Dubbletter page (`/o/:orgSlug/dubbletter`, ⌘K "Hitta dubbletter") lists likely
duplicate pairs across the organization; #42 only checks the one record being created.

- **Pairs** (`crm.dedupe.candidates`, `GET /duplicate-pairs`). Strong reasons: the same
  domain (never a free-mail domain, and not when both companies have different
  organisationsnummer), the same LinkedIn URL, and for contacts the same phone number in
  either field. A weak reason is a name similarity of at least 0.55. Organisationsnummer
  and e-mail addresses are unique per organization already, so they never pair live
  records. Only live records count: not deleted, not merged. Pairs are computed per
  request and capped at 2 000; there is no background job at this scale.
- **Name similarity under RLS.** The trigram operator is not leakproof, so
  `person_name_keys` (0055) mirrors `company_name_keys` (0033): a lookup table kept by a
  trigger that the app may only read. The security-definer `crm_duplicate_name_pairs`
  reads the organization from `crm_current_org_id()`, never from a parameter.
  `f_normalize_person_name` is the SQL twin of `crm.normalize.names.person_name_key`, and a
  parity test keeps the two in step.
- **"Inte dubbletter"** (`duplicate_dismissals`) hides a pair for every member. It needs
  `records.write`. "Ångra" sets `revoked_at` and never deletes the row. Both steps are
  audited (`duplicates.dismissed`, `duplicates.dismissal_revoked`).
- **Merging** uses #62's `/merge` API from one dialog (`features/dedupe/MergeDialog.tsx`).
  You pick which record stays and which value wins for each differing field, and the
  dialog shows how many related rows move. Differing organisationsnummer need an explicit
  confirmation. On a 409 `stale_write` the dialog loads fresh values. The dialog opens
  from a pair, from "Slå ihop med …" on a record page, and from the bulk bar when exactly
  two rows are ticked.
- **Afterwards.** A merged record's page shows a banner that links to the survivor (from
  the API's `redirect_to`). The survivor lists "Sammanslagna poster"
  (`GET /merge/operations/{entity}/{id}`) with "Ångra" for 30 days, through #62's undo
  preview and undo.

## Frontend

- Feature code goes in `frontend/src/features/<feature>/`, TanStack Query hooks in `frontend/src/api/<resource>.ts` (`useEntityFields`, `useTags`, `useCreateTag`).
- Swedish texts go in `frontend/src/i18n/locales/sv.json` under the feature's namespace (`kunder.*`, `companies.*`, …).
