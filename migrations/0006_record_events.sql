-- Field-level change history (R4, #18): record_events, the generic history trigger,
-- the hard-delete block and the append-only guard. Runs as crm_owner.
-- How to attach history to a new table: docs/architecture/history-and-audit.md.

create table record_events (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    -- organization, membership, invitation; later company, person, deal, ...
    entity_type text not null,
    entity_id uuid not null,
    action text not null
        constraint record_events_action check (
            action in ('created', 'updated', 'deleted', 'restored', 'erased')
        ),
    -- Column name, or "<column>.<key>" for an expanded jsonb column; null for
    -- created/deleted/restored/erased.
    field text,
    old_value jsonb,
    -- For "created": a snapshot of the row without the excluded columns.
    new_value jsonb,
    actor_type text not null
        constraint record_events_actor_type check (
            actor_type in ('user', 'system', 'import', 'integration', 'support')
        ),
    actor_user_id uuid,
    source text not null,
    request_id text,
    -- txid_current(): the fields of one save form one change set.
    tx_id bigint not null,
    occurred_at timestamptz not null default now()
);

create index record_events_entity_idx
    on record_events (organization_id, entity_type, entity_id, occurred_at desc, id);
create index record_events_org_time_idx on record_events (organization_id, occurred_at desc);
create index record_events_actor_idx
    on record_events (organization_id, actor_user_id, occurred_at desc);

select crm_enable_org_rls('record_events');

-- Append-only for the app: it may read and insert (through the trigger) only.
revoke update, delete, truncate on record_events from crm_app;

-- A history value; anything over 64 KB is stored as its hash.
create function crm_history_value(value jsonb) returns jsonb
language sql immutable
set search_path = pg_catalog, public
as $$
    select case
        when value is null then null
        when octet_length(value::text) > 65536 then jsonb_build_object(
            'truncated', true,
            'sha256', encode(sha256(convert_to(value::text, 'UTF8')), 'hex')
        )
        else value
    end
$$;

-- Called by the trigger below, which runs as the writing role.
grant execute on function crm_history_value(jsonb) to crm_app;

-- The generic history trigger (AFTER INSERT OR UPDATE, FOR EACH ROW). Arguments:
--   TG_ARGV[0] entity type, TG_ARGV[1] excluded columns (text[] literal),
--   TG_ARGV[2] jsonb columns diffed per top-level key (text[] literal).
-- SECURITY INVOKER on purpose: its inserts into record_events pass the RLS WITH CHECK,
-- so history can only be written into the organization of the transaction.
create function crm_track_changes() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
declare
    entity_type text := TG_ARGV[0];
    excluded text[] := coalesce(TG_ARGV[1], '{}')::text[];
    expanded text[] := coalesce(TG_ARGV[2], '{}')::text[];
    actor_type text := nullif(current_setting('app.actor_type', true), '');
    actor_user_id uuid := nullif(current_setting('app.user_id', true), '')::uuid;
    source text := nullif(current_setting('app.source', true), '');
    request_id text := nullif(current_setting('app.request_id', true), '');
    tx bigint := txid_current();
    new_row jsonb;
    old_row jsonb;
    org_id uuid;
    entity_id uuid;
    col text;
    sub text;
    old_val jsonb;
    new_val jsonb;
begin
    if actor_type is null then
        raise exception
            'history: app.actor_type is not set for this write to %; use org_tx/system_tx, '
            'or set app.actor_type (and app.source) in the migration', TG_TABLE_NAME
            using errcode = 'insufficient_privilege',
                  hint = 'docs/architecture/history-and-audit.md';
    end if;
    source := coalesce(source, actor_type);

    new_row := to_jsonb(NEW) - excluded;
    entity_id := (new_row ->> 'id')::uuid;
    org_id := case
        when TG_TABLE_NAME = 'organizations' then entity_id
        else (to_jsonb(NEW) ->> 'organization_id')::uuid
    end;

    if TG_OP = 'INSERT' then
        insert into record_events
            (organization_id, entity_type, entity_id, action, field, old_value, new_value,
             actor_type, actor_user_id, source, request_id, tx_id)
        values
            (org_id, entity_type, entity_id, 'created', null, null,
             crm_history_value(new_row), actor_type, actor_user_id, source, request_id, tx);
        return null;
    end if;

    old_row := to_jsonb(OLD) - excluded;

    -- Soft delete and restore are one event each, not field changes.
    if new_row ? 'deleted_at' then
        if old_row -> 'deleted_at' = 'null'::jsonb and new_row -> 'deleted_at' <> 'null'::jsonb then
            insert into record_events
                (organization_id, entity_type, entity_id, action, actor_type, actor_user_id,
                 source, request_id, tx_id)
            values
                (org_id, entity_type, entity_id, 'deleted', actor_type, actor_user_id, source,
                 request_id, tx);
        elsif old_row -> 'deleted_at' <> 'null'::jsonb
                and new_row -> 'deleted_at' = 'null'::jsonb then
            insert into record_events
                (organization_id, entity_type, entity_id, action, actor_type, actor_user_id,
                 source, request_id, tx_id)
            values
                (org_id, entity_type, entity_id, 'restored', actor_type, actor_user_id, source,
                 request_id, tx);
        end if;
        new_row := new_row - array['deleted_at', 'deleted_by_user_id'];
        old_row := old_row - array['deleted_at', 'deleted_by_user_id'];
    end if;

    for col in select jsonb_object_keys(new_row) loop
        if col = any(expanded)
                and jsonb_typeof(coalesce(new_row -> col, '{}')) in ('object', 'null')
                and jsonb_typeof(coalesce(old_row -> col, '{}')) in ('object', 'null') then
            for sub in
                select jsonb_object_keys(coalesce(new_row -> col, '{}'))
                union
                select jsonb_object_keys(coalesce(old_row -> col, '{}'))
            loop
                old_val := old_row -> col -> sub;
                new_val := new_row -> col -> sub;
                if old_val is distinct from new_val then
                    insert into record_events
                        (organization_id, entity_type, entity_id, action, field, old_value,
                         new_value, actor_type, actor_user_id, source, request_id, tx_id)
                    values
                        (org_id, entity_type, entity_id, 'updated', col || '.' || sub,
                         crm_history_value(old_val), crm_history_value(new_val), actor_type,
                         actor_user_id, source, request_id, tx);
                end if;
            end loop;
        elsif (old_row -> col) is distinct from (new_row -> col) then
            insert into record_events
                (organization_id, entity_type, entity_id, action, field, old_value, new_value,
                 actor_type, actor_user_id, source, request_id, tx_id)
            values
                (org_id, entity_type, entity_id, 'updated', col,
                 crm_history_value(old_row -> col), crm_history_value(new_row -> col),
                 actor_type, actor_user_id, source, request_id, tx);
        end if;
    end loop;
    return null;
end
$$;

-- BEFORE DELETE on every tracked table: business rows are soft-deleted (R4). Only the
-- audited erasure function (#19), a SECURITY DEFINER function owned by crm_owner that
-- sets crm.erasure for its transaction, may hard-delete.
create function crm_block_hard_delete() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    if current_setting('crm.erasure', true) = 'on' and current_user = 'crm_owner' then
        return OLD;
    end if;
    raise exception 'hard delete not allowed; use soft delete (table %)', TG_TABLE_NAME
        using errcode = 'insufficient_privilege';
end
$$;

-- record_events is append-only. Only the redaction function (#19), a SECURITY DEFINER
-- function owned by crm_owner that sets crm.redaction, may change or remove rows.
create function crm_block_history_mutation() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    if current_setting('crm.redaction', true) = 'on' and current_user = 'crm_owner' then
        return case when TG_OP = 'DELETE' then OLD else NEW end;
    end if;
    raise exception 'record_events is append-only'
        using errcode = 'insufficient_privilege';
end
$$;

create trigger record_events_append_only before update or delete on record_events
    for each row execute function crm_block_history_mutation();

-- Attach history to a table (call it in the migration that creates the table):
--   select crm_track_history('companies', 'company', exclude => '{token_hash}');
-- updated_at, updated_by_user_id and search_vector are always excluded; list secret-like
-- columns in `exclude`. Also blocks hard deletes and revokes DELETE from crm_app.
create function crm_track_history(
    tbl regclass,
    entity_type text,
    exclude text[] default '{}',
    expand_jsonb text[] default '{}'
) returns void
language plpgsql
set search_path = pg_catalog, public
as $$
declare
    excluded text[] := array(
        select distinct unnest(
            exclude || array['updated_at', 'updated_by_user_id', 'search_vector']
        ) order by 1
    );
begin
    execute format('drop trigger if exists crm_track_changes on %s', tbl);
    execute format(
        'create trigger crm_track_changes after insert or update on %s for each row '
        'execute function crm_track_changes(%L, %L, %L)',
        tbl, entity_type, excluded::text, expand_jsonb::text
    );
    execute format('drop trigger if exists crm_block_hard_delete on %s', tbl);
    execute format(
        'create trigger crm_block_hard_delete before delete on %s for each row '
        'execute function crm_block_hard_delete()',
        tbl
    );
    execute format('revoke delete on %s from crm_app', tbl);
end
$$;

-- last_seen_at is activity, not a change to the membership (written hourly, #16).
select crm_track_history('organizations', 'organization', expand_jsonb => '{settings}');
select crm_track_history('memberships', 'membership', exclude => '{last_seen_at}');
