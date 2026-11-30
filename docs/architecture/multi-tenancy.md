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

- `organizations` is scoped by its own `id` (listed in `GLOBAL_TABLES`). `crm_app` sees the current organization and every organization the current user has a membership in, active or deactivated (for the org switcher). It may update only the current organization and cannot insert: organizations are created by `crm_owner` (a SECURITY DEFINER function in #28, a migration or an operator), which has its own select and insert policies. Never hard-deleted; `archived_at` marks an archived organization.
- `memberships` (`organization_id`, `user_id`, `role` owner/admin/member/read_only, `status` active/deactivated) is unique per `(organization_id, user_id)`. `crm_app` sees the current organization's memberships and the current user's own, and inserts or updates only in the current organization. Leaving is a deactivation; memberships are never hard-deleted (GDPR erasure, #116, is the only exception).
- `users.last_active_organization_id` remembers the organization a user worked in last.
- Slugs (`crm.tenant.slug`): `slugify("Älgamo Software AB") == "algamo-software-ab"`; 3–40 lower-case ASCII letters, digits and inner hyphens; reserved: `admin`, `api`, `new`, `ny`, `invite`, `login`, `settings`. `unique_slug` appends `-2`, `-3`, … and asks the definer function `crm_slug_exists()`, because RLS hides other organizations from `crm_app`.

## Org-scoped table convention

Every business table, in every epic, follows [org-table-template.sql](org-table-template.sql) (the tenancy tests execute it, so it stays valid):

- `id uuid primary key default gen_random_uuid()` and `organization_id uuid not null references organizations (id) on delete restrict`.
- `created_at`, `created_by_user_id`, `updated_at` (kept current by the `set_updated_at()` trigger), `updated_by_user_id`, `deleted_at`, `deleted_by_user_id`. These names are canonical.
- **Optimistic concurrency** uses `updated_at` as the token: the client sends `expected_updated_at` and the update has `where ... and updated_at = %s`; zero rows means someone else changed the record (`409`, #16). No `version` column.
- `unique (organization_id, id)`, so child tables reference parents with a **composite foreign key** `(organization_id, parent_id) references parent (organization_id, id)`. A child row in organization A can then never point at a parent in organization B, whatever the application does.
- An index whose first column is `organization_id`, at least `(organization_id, deleted_at)`.
- Business-unique keys are **partial** unique indexes `where deleted_at is null`.
- `text` plus a `check` constraint instead of Postgres enum types, so later migrations can add values.
- In the same migration: `select crm_enable_org_rls('<table>');` (ENABLE + FORCE + the `org_isolation` policy for every command) and, once #18 has landed, `select crm_track_history('<table>');`.
- **No hard deletes** by the app (R4): soft delete with `deleted_at` (#21).

Because `FORCE` applies the policies to `crm_owner` too, a data backfill inside a migration must set `app.org_id` per organization (and `app.actor_type`, #18) before it touches org-scoped rows.

## SECURITY DEFINER functions

A definer function runs with its owner's (`crm_owner`) rights. Every one of them:

- declares a fixed search path that starts with `pg_catalog` (`set search_path = pg_catalog, public`, or `pg_catalog, pg_temp` with schema-qualified names), so a caller cannot shadow a table or function; `pg_temp`, if named, comes last;
- has `EXECUTE` revoked from `PUBLIC` and granted to `crm_app` explicitly;
- does one narrow thing and returns as little as possible (`crm_slug_exists(text)` returns only a boolean).
