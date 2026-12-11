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

## What caused a change: `source_ref` and `source_detail` (#60)

`record_events.source_ref` (text) and `source_detail` (jsonb) say which import batch, merge or undo made a change, and e.g. the file row. They default to the transaction settings `app.source_ref` / `app.source_detail` (migration 0055), so the trigger is unchanged and every writer that never sets them writes NULL. Set them with `crm.history.context.set_history_context(conn, source=..., source_ref=..., detail=..., actor_type=..., user_id=...)`; it may be called again within one transaction (the import calls it per file row). The timeline (`crm.timeline`) returns both in a history item's payload and never merges groups with different `source_ref`.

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

## Soft delete and the Papperskorg

Deleting a record moves it to the Papperskorg (#21); nothing is lost and anything can be restored. An entity takes part when it is registered with `soft_deletable=True` (its table has `deleted_at`/`deleted_by_user_id`, as in the org-table template).

- `crm.entities.soft_delete.soft_delete(conn, ctx, entity_type, ids)` (`records.delete`) and `restore(conn, ctx, entity_type, ids, restore_parents=None)` (`records.restore_any`, or `records.restore_own` for one's own deletions). Both are idempotent: a second delete or a concurrent one changes nothing and writes no history. The trigger writes the `deleted`/`restored` events.
- A restore whose business key is taken by an active record fails with `restore_conflict` (the registry's `unique_constraints` name the field). A parent (`parent_refs`) still in the Papperskorg fails with `needs_parent_restore` unless the caller decides: `restore_parents=True` restores both, `False` only this record.
- Endpoints: `POST /api/o/{slug}/records/{entity_type}/delete` and `.../restore`, `GET /api/o/{slug}/trash` (members see their own deletions, owners and admins everything). Entity pages may call the service from their own endpoints.
- Frontend: `useDeleteWithUndo()` (toast with "Ångra" for 10 seconds), `DeletedRecordBanner`, `RestoreParentDialog`, and the Papperskorg page `/o/:slug/trash`.
- No "Töm papperskorgen", no permanent delete and no automatic purge; hard delete is only the audited GDPR erasure.

## Audit log

`audit_log` (#19) records what is not a field change: every mutating request, and sensitive actions such as invitations, role changes, handovers, exports and GDPR redaction. It is append-only and org-scoped with row-level security; platform-level rows (`organization_id` null, e.g. sign-in) are never visible to the app.

### Every mutating request

Each `POST`/`PUT`/`PATCH`/`DELETE` gets exactly one `http.request` row:

- A successful change in an organization: the first `org_tx` of the request writes the row **inside the business transaction**, just before commit (`outcome = success`). If the audit insert fails, the change rolls back.
- Everything else (403, 404, 500, CSRF rejections, sign-in and sign-out, requests that never opened an `org_tx`): `crm.audit.middleware.AuditMiddleware` writes the row after the response in its own transaction, with `outcome` `denied` (401/403/404) or `error`. It is written in the organization when the caller's membership was resolved, otherwise at platform level through the definer function `crm_insert_platform_audit`.

What is stored: the route **template** (`/api/o/{org_slug}/items/{item_id}`, never the raw path or query string), path parameters named `*_id` with UUID values (`metadata.path_ids`), the status, the request id, the user agent (300 characters) and the client IP truncated to /24 (IPv4) or /48 (IPv6). Request bodies are never stored.

`org_tx(ctx, audit=False)` is for bookkeeping that is not the request's own work (the hourly `last_seen_at` update).

### Semantic actions

`crm.audit.actions.CATALOG` maps each action to a pydantic metadata model; every model rejects keys named `token`, `link`, `password` or `body`, at any depth. Record one with

```python
async with org_tx(ctx) as conn:
    ...  # the change
    await log_audit(
        conn,
        ctx,
        "member.role_changed",
        target=("membership", membership_id),
        metadata={"from_role": "member", "to_role": "admin"},
    )
```

`log_audit` writes in the caller's transaction, so the action and the change commit or roll back together. A new action needs a catalog entry and a Swedish label `audit.actions.<area>.<verb>` in `frontend/src/i18n/locales/sv.json` and `frontend/src/lib/audit.ts` (`tests/unit/test_audit_actions.py` checks both).

### Redaction and erasure (GDPR)

The only exceptions to append-only, both `SECURITY DEFINER` functions owned by `crm_owner` that act only in the transaction's own organization:

- `crm_redact_entity_history(org_id, entity_type, entity_id, reason)` replaces that entity's `old_value`/`new_value` in `record_events` with `{"redacted": true}`, scrubs the `metadata` of audit rows targeting it, and writes `gdpr.history_redacted` with the reason and the counts.
- `crm_hard_delete_for_erasure(table, org_id, id, reason)` deletes exactly one row of a tracked table (setting `crm.erasure` for itself), writes one `erased` history event and one `gdpr.record_erased` audit row, and returns whether a row was deleted (`false` for another organization's id).

The GDPR erasure flow (#116) calls them. Setting `crm.erasure` or `crm.redaction` yourself does nothing: the guards also require `current_user = 'crm_owner'`.

The second path is offboarding a whole organization (#118, [runbook](../runbooks/offboard-organization.md)). `crm_purge_org_batch(org_id, table, limit)` and `crm_purge_org_finish(org_id)` (SECURITY DEFINER, `crm_owner`) refuse unless the organization is `offboarding` past its scheduled date. They then set the flags themselves, together with `crm.org_purge = <org_id>`, which the `org_purge` delete policy on every organization-scoped table (and on `organizations`) checks. The organization's history and audit log are deleted with it, last. What remains is the tombstone `org_offboarding_log` and a platform audit row `org.purged`.

## Granskningslogg (audit log viewer)

Owners and admins (`audit.read`) read their organization's log under Inställningar → Granskningslogg (#27): `GET /api/o/{org_slug}/audit-log` (`src/crm/api/audit_log.py`, queries in `src/crm/audit/query.py`). Filters combine with AND and live in the page's URL: whole days `from`/`to` in the organization's time zone, `actor`, `actions` (audit rows only), `include_requests` (`http.request` rows, off by default) and `include_record_events` (`record_events` grouped into one row per saved change set: same transaction, record and actor). Cursor `(occurred_at, id)`, 50 per page, newest first. Platform rows never appear.

The export is `POST /api/o/{org_slug}/audit-log/export.csv` with the same filter as JSON. It is a POST because it writes `audit.exported` (with the filter and row count) in the same transaction, and GET requests never write (#103). The output is at most 20,000 rows (`X-CRM-Export-Truncated` says when there were more), as UTF-8 with a BOM and `;` separators. Cells go through `crm.common.csv_safe`, which neutralizes values starting with `=`, `+`, `-`, `@`, a tab or a CR. Columns hold codes and data, never Swedish labels (R5): action keys (record rows as `record.<action>`), outcome, `actor_status` (`active`, `inactive`, `former_member`), and the metadata as JSON.
