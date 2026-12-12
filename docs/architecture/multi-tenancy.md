# Multi-tenancy

One deployment serves several organizations (Älgamo Software AB, an organization that uses the CRM for free, a partner organization with rotating members). Every business row belongs to exactly one organization, and one organization never sees another's data ([R3](../hard-rules.md#r3-tenant-isolation)).

## Two independent layers

1. **Application SQL** filters every query by `organization_id` explicitly (#16).
2. **Postgres row-level security** with `FORCE ROW LEVEL SECURITY`. The API and worker connect as `crm_app`, which is not a superuser, has no `BYPASSRLS` and owns no table, so the policies always apply to it. The organization and user of a request are set per transaction:

   ```sql
   select set_config('app.org_id', %s, true), set_config('app.user_id', %s, true);
   ```

   `true` makes the setting transaction-local (the `SET LOCAL` equivalent that accepts bind parameters). The policies read it through `crm_current_org_id()` and `crm_current_user_id()`, which return NULL when it is unset, so **a query without an organization sees no rows and every insert fails** (fail closed).

A bug in one layer is caught by the other.

## Roles

| Role | Purpose |
|:--|:--|
| `crm_owner` | Owns the schema, tables and functions; runs migrations. |
| `crm_app` | Runtime role. `NOSUPERUSER NOBYPASSRLS`, owns nothing, cannot create tables. |

`crm_app` must not own tables: a table owner bypasses row-level security unless it is forced, and an owner can turn it off. Role creation is described in [database.md](../database.md#roles).

Privileges from migration `0004_organizations_memberships.sql` on:

- `crm_app` gets `SELECT, INSERT, UPDATE` on new tables, **no `DELETE`**. A table that legitimately needs physical deletes (a junction table, a cache) grants it in its own migration with a comment saying why.
- New functions are not executable by `PUBLIC`; each one is granted to `crm_app` explicitly.
- Nobody but the owner can create objects in the `public` schema.

## Organizations and memberships

- `organizations` is scoped by its own `id` (listed in `GLOBAL_TABLES`). `crm_app` sees the current organization and every organization the current user has a membership in, active or deactivated (for the org switcher). It may update only the current organization and cannot insert: organizations are created by `crm_owner` (a SECURITY DEFINER function in #28, a migration or an operator), which has its own select and insert policies. Never hard-deleted by the app; `archived_at` marks an archived organization. The one exception is the operator's offboarding (#118): `status = 'offboarding'` makes it read-only (409 `org_offboarding` on every mutating request) until the nightly `org_purge` deletes it with all its rows ([runbook](../runbooks/offboard-organization.md)).
- `memberships` (`organization_id`, `user_id`, `role` owner/admin/member/read_only, `status` active/deactivated) is unique per `(organization_id, user_id)`. `crm_app` sees the current organization's memberships and the current user's own, and inserts or updates only in the current organization. Leaving is a deactivation; memberships are never hard-deleted (GDPR erasure, #116, and the purge of an offboarded organization, #118, are the only exceptions).
- `users.last_active_organization_id` remembers the organization a user worked in last.
- Slugs (`crm.tenant.slug`): `slugify("Älgamo Software AB") == "algamo-software-ab"`; 3–40 lower-case ASCII letters, digits and inner hyphens; reserved: `admin`, `api`, `new`, `ny`, `invite`, `login`, `settings`. `unique_slug` appends `-2`, `-3`, … and asks the definer function `crm_slug_exists()`, because RLS hides other organizations from `crm_app`.

## Requests and transactions

**The organization comes from the URL.** Org-scoped API areas are mounted with `crm.tenant.routing.org_router()` under `/api/o/{org_slug}/...`; the frontend's tenant pages live under `/o/:orgSlug/...`, so two browser tabs can work in two organizations. An `organization_id` in a body or query string is never trusted.

**`get_org_context`** (`crm.tenant.context`), the dependency of every `org_router()` route, loads the organization and the caller's membership from the database on every request (role and status are never cached in the session, so a change applies to the member's next request):

- unknown slug, archived organization or no membership: `404 not_found` with the same body, so the existence of an organization is not revealed;
- deactivated membership: `403 membership_deactivated` with `organization_name`;
- otherwise an `OrgContext(org, membership, user, request_id, db)`; `org_id` goes into the log context, and `memberships.last_seen_at` / `users.last_active_organization_id` are updated after the response, at most once an hour.

**Transactions** (`crm.tenant.tx`) open a pool transaction as `crm_app` and set `app.org_id`, `app.user_id`, `app.actor_type`, `app.source` (`ui`, `import`, `api`, `email-sync`, `system`, `handover`, `seed`) and `app.request_id` with `set_config(..., true)`, so the values vanish at commit or rollback:

| Helper | Use |
|:--|:--|
| `org_tx(ctx, source="ui")` | every request in an organization |
| `system_tx(db, org_id, source)` | background jobs, one transaction per organization (`actor_type = system`) |
| `integration_tx(db, org_id)` | a public API request with an organization's API key (#135, `actor_type = integration`, `source = api`; no user). Writes (#136) also set `source_ref` / `source_detail` to the key |
| `user_tx(db, user_id)` | the caller's own memberships (`/api/me/organizations`, the `/` redirect) |
| `bootstrap_tx(db, org_id, user_id, source)` | only invitation acceptance (#25) and organization creation (#28) |
| `unsafe_cross_org(db, reason=...)` | only invitation lookup, organization creation, the membership list, the platform admin's user list and the public API's key lookup |

`tests/unit/test_tx_import_guard.py` fails when `bootstrap_tx` or `unsafe_cross_org` is used elsewhere, or when a module in `src/crm/api/` takes pool connections itself (the auth modules, which touch only global tables, are listed there).

**Scoped SQL helpers** (`crm.tenant.scoped`) for tables that follow the convention below: `fetch_one_scoped` (another organization's id is simply not found), `list_scoped` (hides soft-deleted rows), `insert_scoped` (always takes `organization_id`, `created_by_user_id` and `updated_by_user_id` from the context) and `update_scoped` (with `expected_updated_at`, a row changed in the meantime raises `StaleWriteError`, HTTP `409 stale_write`, and nothing is written). They filter by `organization_id` explicitly although RLS filters too.

**Roles and permissions** (#17). Four fixed roles: `owner` (Ägare), `admin` (Administratör), `member` (Medlem), `read_only` (Läsare). The permission matrix is data in `crm.auth.permissions`; code asks for a permission, never for a role (`can(ctx, "records.write")`, `require_permission(...)` → 403 `forbidden`), and `tests/unit/test_permissions.py` fails on role comparisons anywhere else, in Python or the frontend. `OrgContext.permissions` comes from the membership role on every request, and `GET /api/o/{slug}/context` returns the list; the frontend's `usePermission` and `<Can>` only hide or disable controls.

**Org endpoints.** Every endpoint under `/api/o/` is declared with `crm.tenant.endpoints.org_endpoint(router, method, path, permission=..., kind=..., isolation=...)`. `isolation` is a fixture builder for the isolation suite (#20) or `NO_RECORD_INPUT` with a `reason`; `tests/unit/test_endpoint_registry.py` fails on any other route there.

**Platform admin.** Users listed by id in `PLATFORM_ADMIN_USER_IDS` (never by email) may create organizations (#28) and manage accounts: list users with their memberships, invite into any organization, make reset links and (de)activate accounts ([runbooks/users.md](../runbooks/users.md)). It is not a role: without a membership a platform admin gets the same 404 as anyone else, unless an owner granted them temporary support access ([support-access.md](../security/support-access.md), #33).

**Members** (#26, `crm.tenant.members`, settings section Medlemmar). Members are deactivated, never deleted, so their names stay in timelines ("Erik (inaktiv)"). Deactivation works **immediately**: the membership is loaded on every request, so the member's next request in that organization gets `membership_deactivated`, while their other organizations are unaffected. Sessions are revoked only when the person has no active membership left anywhere (`crm_active_membership_count`). Every organization keeps at least one active owner: role changes, deactivations and leaving lock the active owner memberships (`SELECT ... FOR UPDATE`) and refuse with `last_owner`. Nobody changes their own role except an owner stepping down while another owner exists; only owners touch owners. Other epics react to deactivation through `crm.tenant.hooks.on_membership_deactivated`, inside the same transaction; the hook gets a `MembershipDeactivated` event (organization, membership row, actor, reason `removed`, `left` or `access_until`), not an `OrgContext`, because the system can be the actor.

**End dates** (#32). `memberships.access_until` ("Åtkomst till och med", set on Medlemmar or in the Ny period flow by `members.manage`; an owner's only by owners) is the last day a member has access. The hourly job `membership_expiry` deactivates a membership once the organization's local date has passed it: actor system, the same hooks, audit `member.deactivated` with `reason: access_until`. It never deactivates the last active owner; admins then see a banner. Reactivating clears the date. `GET /members/expiry` feeds the admin banner "{n} medlemskap upphör inom 14 dagar" (the CRM sends no reminder, R1). **Ny period** (`/settings/members/new-period`) sets end dates for leavers and creates invitation links for a pasted list of addresses with `POST /invitations/bulk` (one role per batch, at most 100 addresses, the cap of 50 pending invitations still applies; invalid, repeated, already-member and already-invited addresses are reported, not created). The links are shown once for the admin to copy.

**Invitations** (#24, `crm.tenant.invitations`). The only way into an organization is an invitation link: there is no self-signup, and the CRM sends no email (R1). An admin (`members.invite`; Ägare only by owners) creates it for an e-mail address and role; the response contains the link `{APP_BASE_URL}/invite/{token}` once, and the admin copies it or opens a prefilled message in their own mail client (`frontend/src/lib/mailto.ts`). Only the SHA-256 of the token is stored; `token_hash` is excluded from history and the token never reaches logs or audit metadata. Links expire after 14 days, can be rotated (the old link stops working) or revoked, at most 50 are pending per organization. `crm_lookup_invitation(token_hash)` (SECURITY DEFINER) resolves a link before any organization context exists (#25). Opening `/invite/{token}` (#25) the invitee joins with the account they are signed in with, with "Gå med med Microsoft" (the OAuth purpose `invite` carries the invitation id, never the token; a new Microsoft user is created for the invitation's address and linked by tenant id + object id) or by creating a password account. When `require_email_match` is set the account's e-mail must be the invitation's. Acceptance runs in one `bootstrap_tx` that locks the invitation and creates the membership, or reactivates an earlier deactivated membership on the same row so its history stays together. The public endpoints are rate limited per IP (10 per 10 minutes).

**Signing in without a membership.** `can_sign_in(user)` stays `user.is_active`: a user whose memberships all ended (or the platform admin before creating the first organization, #28) can still sign in and lands on `/no-organization`. Every organization endpoint still requires an active membership.

## Org-scoped table convention

Every business table, in every epic, follows [org-table-template.sql](org-table-template.sql) (the tenancy tests execute it, so it stays valid):

- `id uuid primary key default gen_random_uuid()` and `organization_id uuid not null references organizations (id) on delete restrict`.
- `created_at`, `created_by_user_id`, `updated_at` (kept current by the `set_updated_at()` trigger), `updated_by_user_id`, `deleted_at`, `deleted_by_user_id`. These names are canonical.
- **Optimistic concurrency** uses `updated_at` as the token: the client sends `expected_updated_at` and the update has `where ... and updated_at = %s`; zero rows means someone else changed the record (`409`, #16). No `version` column.
- `unique (organization_id, id)`, so child tables reference parents with a **composite foreign key** `(organization_id, parent_id) references parent (organization_id, id)`. A child row in organization A can then never point at a parent in organization B, whatever the application does.
- An index whose first column is `organization_id`, at least `(organization_id, deleted_at)`.
- Business-unique keys are **partial** unique indexes `where deleted_at is null`.
- `text` plus a `check` constraint instead of Postgres enum types, so later migrations can add values.
- In the same migration: `select crm_enable_org_rls('<table>');` (ENABLE + FORCE + the `org_isolation` policy for every command) `select crm_track_history('<table>', '<entity_type>');` (field-level history, see [history-and-audit.md](history-and-audit.md)) and the entity type in `crm.entities.registry`.
- **No hard deletes** by the app (R4): soft delete with `deleted_at` (#21).

Because `FORCE` applies the policies to `crm_owner` too, a data backfill inside a migration must set `app.org_id` per organization, and `app.actor_type` / `app.source` for the history trigger, before it touches org-scoped rows.

## SECURITY DEFINER functions

A definer function runs with its owner's (`crm_owner`) rights. Every one of them:

- declares a fixed search path that starts with `pg_catalog` (`set search_path = pg_catalog, public`, or `pg_catalog, pg_temp` with schema-qualified names), so a caller cannot shadow a table or function; `pg_temp`, if named, comes last;
- has `EXECUTE` revoked from `PUBLIC` and granted to `crm_app` explicitly;
- does one narrow thing and returns as little as possible (`crm_slug_exists(text)` returns only a boolean).

## Record owner (Ansvarig)

Every ownable record (companies, contacts, deals, follow-ups) has one owner, set up in one way (#30):

- **Column.** The migration that creates the table calls `select crm_add_owner_column('<table>')` (or `crm_add_owner_column('follow_ups', 'assignee_user_id')`). The helper adds a nullable uuid column, a composite foreign key `(organization_id, <col>) → memberships (organization_id, user_id)` and an index on `(organization_id, <col>)`. The foreign key makes an owner from another organization impossible at database level. A null owner skips the check, and the key stays valid after a member is deactivated, because memberships are never hard-deleted. GDPR erasure of a user (#116) must null the owner columns in the same transaction.
- **Registry.** The entity declares `ownable=Ownable(column, label_key)` (label "Ansvarig" by default) and a `user` field spec for the column, so owner changes show in the timeline with names ("ändrade Ansvarig: Anna → Erik").
- **Default.** `insert_scoped` makes the creator the owner unless the caller names one. Imports and worker jobs pass an explicit owner or `None`.
- **Changing the owner.** `crm.entities.ownership.set_owner` and `POST /api/o/{slug}/records/{entity_type}/owner` `{"ids", "user_id"}` (`records.write`, bulk). The new owner must be an active member who can edit (Ägare, Administratör, Medlem); anyone else gets 422 `owner_not_assignable`. `GET /api/o/{slug}/members/assignable` lists who qualifies.
- **Lists and saved views** use `owner_filter(ctx, entity, "me" | "user" | "empty" | "inactive")`. "Inactive" means the owner is deactivated or a Läsare. `owned_record_counts` gives counts per type for the members page and handover (#31).
- **UI.** `<MemberPicker>` (combobox; search ignores case and diacritics; shortcuts "Jag" and "Ingen") and `<OwnerCell>` (read-only; "(inaktiv)" / "(Läsare)" with a hand-over warning). A Läsare sees the owner but gets no picker.
