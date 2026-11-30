-- Append-only audit log of every mutating request and sensitive action (R4, #19), plus
-- the two audited exceptions to append-only history: GDPR redaction and erasure.
-- Runs as crm_owner. Docs: docs/architecture/history-and-audit.md.

create table audit_log (
    id uuid primary key default gen_random_uuid(),
    -- null = platform level (sign-in, sign-out, requests outside any organization).
    organization_id uuid references organizations (id) on delete restrict,
    occurred_at timestamptz not null default now(),
    actor_user_id uuid,
    actor_type text not null
        constraint audit_log_actor_type check (
            actor_type in ('user', 'system', 'import', 'integration', 'support')
        ),
    -- Validated against the catalog in crm.audit.actions.
    action text not null,
    target_type text,
    target_id uuid,
    http_method text,
    -- The route template (/api/o/{org_slug}/...), never the raw path or query string.
    route text,
    status_code int,
    outcome text not null default 'success'
        constraint audit_log_outcome check (outcome in ('success', 'denied', 'error')),
    request_id text,
    -- Never secrets, tokens, links, passwords or email bodies.
    metadata jsonb not null default '{}',
    -- IPv4 /24, IPv6 /48: the full address is personal data and not needed.
    ip_truncated inet,
    user_agent text constraint audit_log_user_agent_length check (char_length(user_agent) <= 300)
);

create index audit_log_org_time_idx on audit_log (organization_id, occurred_at desc, id);
create index audit_log_org_action_idx on audit_log (organization_id, action, occurred_at desc);

alter table audit_log enable row level security;
alter table audit_log force row level security;

-- Organization rows are visible inside their organization; platform rows (null) never
-- to the app.
create policy audit_log_select on audit_log for select
    using (organization_id = crm_current_org_id());
create policy audit_log_insert on audit_log for insert
    with check (organization_id is not distinct from crm_current_org_id());
-- The owner (definer functions below) writes platform rows and redacts metadata.
create policy audit_log_platform_insert on audit_log for insert to crm_owner
    with check (organization_id is null);
create policy audit_log_redaction on audit_log for update to crm_owner
    using (organization_id = crm_current_org_id())
    with check (organization_id = crm_current_org_id());

create trigger audit_log_append_only before update or delete on audit_log
    for each row execute function crm_block_history_mutation();

revoke update, delete, truncate on audit_log from crm_app;

-- A platform-level row (organization_id null), e.g. a sign-in or a request that never
-- reached an organization.
create function crm_insert_platform_audit(
    p_actor_user_id uuid,
    p_actor_type text,
    p_action text,
    p_http_method text,
    p_route text,
    p_status_code int,
    p_outcome text,
    p_request_id text,
    p_metadata jsonb,
    p_ip_truncated inet,
    p_user_agent text
) returns void
language sql security definer
set search_path = pg_catalog, public
as $$
    insert into public.audit_log
        (organization_id, actor_user_id, actor_type, action, http_method, route, status_code,
         outcome, request_id, metadata, ip_truncated, user_agent)
    values
        (null, p_actor_user_id, p_actor_type, p_action, p_http_method, p_route, p_status_code,
         p_outcome, p_request_id, coalesce(p_metadata, '{}'), p_ip_truncated,
         left(p_user_agent, 300))
$$;

revoke execute on function crm_insert_platform_audit(
    uuid, text, text, text, text, int, text, text, jsonb, inet, text
) from public;
grant execute on function crm_insert_platform_audit(
    uuid, text, text, text, text, int, text, text, jsonb, inet, text
) to crm_app;

-- GDPR: replace one entity's history values with {"redacted": true}, scrub the metadata
-- of audit rows about it, and record that it happened. Only in the caller's own
-- organization (the transaction's app.org_id). Called by the erasure flow (#116).
create function crm_redact_entity_history(
    p_org_id uuid, p_entity_type text, p_entity_id uuid, p_reason text
) returns jsonb
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    events_redacted int;
    audit_redacted int;
begin
    if p_org_id is null or p_org_id is distinct from crm_current_org_id() then
        raise exception 'redaction: organization does not match the transaction'
            using errcode = 'insufficient_privilege';
    end if;
    if coalesce(btrim(p_reason), '') = '' then
        raise exception 'redaction needs a reason';
    end if;

    perform set_config('crm.redaction', 'on', true);
    update public.record_events
        set old_value = case when old_value is null then null else '{"redacted": true}'::jsonb end,
            new_value = case when new_value is null then null else '{"redacted": true}'::jsonb end
        where organization_id = p_org_id
          and entity_type = p_entity_type
          and entity_id = p_entity_id;
    get diagnostics events_redacted = row_count;
    update public.audit_log
        set metadata = '{"redacted": true}'::jsonb
        where organization_id = p_org_id
          and target_type = p_entity_type
          and target_id = p_entity_id;
    get diagnostics audit_redacted = row_count;
    perform set_config('crm.redaction', 'off', true);

    insert into public.audit_log
        (organization_id, actor_user_id, actor_type, action, target_type, target_id,
         request_id, metadata)
    values
        (p_org_id, crm_current_user_id(),
         coalesce(nullif(current_setting('app.actor_type', true), ''), 'system'),
         'gdpr.history_redacted', p_entity_type, p_entity_id,
         nullif(current_setting('app.request_id', true), ''),
         jsonb_build_object(
             'reason', p_reason,
             'record_events', events_redacted,
             'audit_rows', audit_redacted
         ));
    return jsonb_build_object('record_events', events_redacted, 'audit_rows', audit_redacted);
end
$$;

revoke execute on function crm_redact_entity_history(uuid, text, uuid, text) from public;
grant execute on function crm_redact_entity_history(uuid, text, uuid, text) to crm_app;

-- GDPR: hard-delete exactly one row of a tracked table in the caller's organization,
-- with one "erased" history event and one gdpr.record_erased audit row. The only way
-- past crm_block_hard_delete (R4). Returns whether a row was deleted.
create function crm_hard_delete_for_erasure(
    p_table regclass, p_org_id uuid, p_id uuid, p_reason text
) returns boolean
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    deleted int;
    entity_type text;
begin
    if p_org_id is null or p_org_id is distinct from crm_current_org_id() then
        return false;
    end if;
    if coalesce(btrim(p_reason), '') = '' then
        raise exception 'erasure needs a reason';
    end if;
    -- The entity type is the first argument of the table's history trigger.
    select (string_to_array(encode(t.tgargs, 'escape'), '\000'))[1] into entity_type
    from pg_trigger t
    where t.tgrelid = p_table and t.tgname = 'crm_track_changes';
    if entity_type is null then
        raise exception 'erasure: % has no history trigger', p_table;
    end if;

    perform set_config('crm.erasure', 'on', true);
    execute format('delete from %s where id = $1 and organization_id = $2', p_table)
        using p_id, p_org_id;
    get diagnostics deleted = row_count;
    perform set_config('crm.erasure', 'off', true);

    if deleted = 0 then
        return false;
    end if;

    insert into public.record_events
        (organization_id, entity_type, entity_id, action, actor_type, actor_user_id, source,
         request_id, tx_id)
    values
        (p_org_id, entity_type, p_id, 'erased',
         coalesce(nullif(current_setting('app.actor_type', true), ''), 'system'),
         crm_current_user_id(),
         coalesce(nullif(current_setting('app.source', true), ''), 'system'),
         nullif(current_setting('app.request_id', true), ''), txid_current());
    insert into public.audit_log
        (organization_id, actor_user_id, actor_type, action, target_type, target_id,
         request_id, metadata)
    values
        (p_org_id, crm_current_user_id(),
         coalesce(nullif(current_setting('app.actor_type', true), ''), 'system'),
         'gdpr.record_erased', entity_type, p_id,
         nullif(current_setting('app.request_id', true), ''),
         jsonb_build_object('reason', p_reason, 'table', p_table::text));
    return true;
end
$$;

revoke execute on function crm_hard_delete_for_erasure(regclass, uuid, uuid, text) from public;
grant execute on function crm_hard_delete_for_erasure(regclass, uuid, uuid, text) to crm_app;
