# History and audit

Every change to every record is kept ([R4](../hard-rules.md#r4-history-for-everything)): who, when, which field, old → new. When a partner organization's sponsor lead leaves, the next person can still see who promised what and when the deal moved.

History is captured **in the database** by a trigger, so every write path (UI, import, email sync, handover, worker jobs, migrations) is covered without application code. The append-only request audit log is a separate mechanism (#19).

## record_events

One row per change, org-scoped with row-level security, append-only:

| Column | Meaning |
|:--|:--|
| `entity_type`, `entity_id` | the record (`organization`, `membership`, later `company`, `person`, `deal`, …) |
| `action` | `created`, `updated`, `deleted`, `restored`, `erased` |
| `field` | the column, or `<column>.<key>` for an expanded jsonb column; null except for `updated` |
| `old_value`, `new_value` | jsonb; `created` stores a snapshot of the row in `new_value`; values over 64 KB become `{"truncated": true, "sha256": "…"}` |
| `actor_type`, `actor_user_id`, `source`, `request_id` | from `app.actor_type`, `app.user_id`, `app.source`, `app.request_id` |
| `tx_id` | `txid_current()`: all fields saved together form one change set |
| `occurred_at` | transaction time |

Rows are never merged when written; the timeline (#22) groups consecutive edits for display only. History is kept indefinitely.

## What the trigger records

- `INSERT` → one `created` row with the snapshot.
- `UPDATE` → one `updated` row per changed column (`IS DISTINCT FROM`); a no-op update writes nothing.
- `deleted_at` null → value is one `deleted` row, value → null one `restored` row; `deleted_at` and `deleted_by_user_id` produce no field rows, other columns changed in the same statement still do.
- Columns listed in `expand_jsonb` are diffed per top-level key: changing `settings.followUp.days` writes `field = 'settings.followUp'` with the old and new `followUp` objects.
- `updated_at`, `updated_by_user_id` and `search_vector` are never recorded.

**No actor, no write.** If `app.actor_type` is not set, the trigger raises `history: app.actor_type is not set …`. `org_tx` and `system_tx` (`crm.tenant.tx`) set it; nothing can skip history by accident.

The trigger runs as the writing role (`SECURITY INVOKER`), so its inserts into `record_events` must pass row-level security: history can only be written into the organization of the transaction.

## Attaching history to a new table

In the migration that creates the table, after `crm_enable_org_rls` ([org-table-template.sql](org-table-template.sql)):

```sql
select crm_track_history('companies', 'company');
select crm_track_history('mailboxes', 'mailbox', exclude => '{access_token_encrypted,refresh_token_encrypted}');
select crm_track_history('organizations', 'organization', expand_jsonb => '{settings}');
```

- The second argument is the entity type; register it in `crm.entities.registry` in the same change (table, label key, display SQL, link, field specs).
- **Exclude** secret-like columns (token hashes, encrypted tokens) and pure activity columns (`memberships.last_seen_at` is excluded: it changes hourly and is not a change to the membership).
- `crm_track_history` also attaches the hard-delete block and revokes `DELETE` on the table from `crm_app`.

## Backfills in migrations

A migration that writes to tracked tables must name the actor, or the trigger stops it. `FORCE ROW LEVEL SECURITY` also binds the owner, so set the organization too, per organization:

```sql
select set_config('app.actor_type', 'system', true),
       set_config('app.source', 'system', true),
       set_config('app.org_id', '<organization id>', true);
update companies set kind = 'customer' where organization_id = '<organization id>' and kind is null;
```

Creating an organization is the one case where the organization does not exist yet: set `app.org_id` to the new organization's id before the insert, so its `created` event lands in it (`tests/integration/tenancy.py:create_org` and the seed do this).

## No hard deletes

`crm_block_hard_delete` (`BEFORE DELETE` on every tracked table) raises `hard delete not allowed; use soft delete`. The only way past it is the transaction-local flag `crm.erasure = on` **while running as `crm_owner`**, i.e. inside the audited erasure function (#19) that the GDPR erasure flow (#116) calls. `crm_app` has no `DELETE` privilege on tracked tables at all, so setting the flag does not help it.

`record_events` itself is append-only the same way: `crm_block_history_mutation` rejects `UPDATE` and `DELETE` unless `crm.redaction = on` and the role is `crm_owner` (the redaction function, #19). `crm_app` has no `UPDATE`, `DELETE` or `TRUNCATE` on it.

`TRUNCATE` fires no row triggers; only the owner may truncate (development and test resets). Production never truncates.
