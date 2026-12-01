-- GDPR erasure of a data subject (art. 17, #116). The one exception to R4: the data is
-- really removed, and the removal itself is recorded. Runs as crm_owner.
-- Docs: docs/security/gdpr.md.

-- 1. The erasure log: who erased which contact, when and why, with counts. No name and no
-- address: the subject is an id and keyed hashes of their addresses. Append-only for the
-- app role; rows are written by crm_gdpr_begin_erasure.
create table gdpr_erasure_log (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    subject_contact_id uuid not null,
    email_hashes text[] not null default '{}',
    erased_at timestamptz not null default now(),
    -- Null when the erasure was replayed from the journal after a restore.
    erased_by uuid references users (id),
    reason text not null
        constraint gdpr_erasure_log_reason check (
            reason in ('subject_request', 'objection', 'retention', 'other')
        ),
    -- The admin's own words; the dialog asks them not to name the person.
    note text constraint gdpr_erasure_log_note_length check (length(note) <= 500),
    replayed boolean not null default false,
    counts jsonb not null default '{}'
);
create index gdpr_erasure_log_organization_idx on gdpr_erasure_log (organization_id, erased_at);
select crm_enable_org_rls('gdpr_erasure_log');
revoke insert, update, delete, truncate on gdpr_erasure_log from crm_app;

-- 2. Suppressions: one row per address of an erased subject, as a per-organization keyed
-- hash (crm.gdpr.email_hash). Mail sync, imports and contact creation check it (#112), so
-- an erased person does not come back. Never a plain address.
create table gdpr_suppressions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    email_hash text not null
        constraint gdpr_suppressions_hash_format check (email_hash ~ '^[0-9a-f]{64}$'),
    created_at timestamptz not null default now(),
    created_by uuid references users (id),
    reason text not null,
    constraint gdpr_suppressions_organization_hash_key unique (organization_id, email_hash)
);
select crm_enable_org_rls('gdpr_suppressions');
revoke update, delete, truncate on gdpr_suppressions from crm_app;

-- 3. The tables an erasure may hard-delete rows from. Owner-managed: the app role can
-- read it, only a migration changes it. Mirrors crm.gdpr.erasure.ERASABLE_TABLES (a test
-- compares them).
create table gdpr_erasable_tables (
    table_name text primary key
);
insert into gdpr_erasable_tables (table_name) values
    ('people'), ('person_emails'), ('person_tags'), ('note_links'), ('notes'),
    ('task_links'), ('tasks'), ('favorites'), ('email_messages'), ('email_participants'),
    ('email_message_sources');
revoke insert, update, delete, truncate on gdpr_erasable_tables from crm_app;
grant select on gdpr_erasable_tables to crm_app;

-- 4. Begin an erasure: checks that the contact belongs to the transaction's organization,
-- writes the log row and marks the transaction. Everything below refuses to work without
-- that mark, so no hard delete happens outside a logged erasure.
create function crm_gdpr_begin_erasure(
    p_contact uuid,
    p_email_hashes text[],
    p_reason text,
    p_actor uuid,
    p_note text default null,
    p_erasure_id uuid default null
) returns uuid
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    org uuid := crm_current_org_id();
    erasure uuid := coalesce(p_erasure_id, gen_random_uuid());
begin
    if org is null then
        raise exception 'erasure: no organization in this transaction'
            using errcode = 'insufficient_privilege';
    end if;
    if not exists (
        select 1 from public.people where id = p_contact and organization_id = org
    ) then
        raise exception 'erasure: the contact is not in this organization'
            using errcode = 'insufficient_privilege';
    end if;
    if nullif(current_setting('crm.gdpr_erasure', true), '') is not null then
        raise exception 'erasure: one erasure per transaction';
    end if;
    -- A replay names the journal's id; if that erasure is already logged here, the
    -- contact came back some other way and this is a new erasure.
    if exists (select 1 from public.gdpr_erasure_log where id = erasure) then
        erasure := gen_random_uuid();
    end if;
    insert into public.gdpr_erasure_log
        (id, organization_id, subject_contact_id, email_hashes, erased_by, reason, note,
         replayed)
    values
        (erasure, org, p_contact, coalesce(p_email_hashes, '{}'), p_actor, p_reason,
         nullif(btrim(p_note), ''), p_erasure_id is not null);
    perform set_config('crm.gdpr_erasure', erasure::text, true);
    return erasure;
end
$$;
revoke all on function crm_gdpr_begin_erasure(uuid, text[], text, uuid, text, uuid) from public;
grant execute on function crm_gdpr_begin_erasure(uuid, text[], text, uuid, text, uuid) to crm_app;

-- 5. Hard-delete rows of one allowlisted table for the erasure begun in this transaction.
-- Their history values are redacted first (the "created" event of a row holds its
-- values), then each row goes through crm_hard_delete_for_erasure (#18): one "erased"
-- event and one gdpr.record_erased audit row per row. Not a second delete mechanism.
create function crm_gdpr_delete_rows(p_table regclass, p_ids uuid[]) returns int
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    org uuid := crm_current_org_id();
    erasure uuid := nullif(current_setting('crm.gdpr_erasure', true), '')::uuid;
    tbl_name text;
    entity text;
    own_rows int;
    why text;
    row_id uuid;
    deleted int := 0;
begin
    if erasure is null or org is null then
        raise exception 'erasure: no erasure was begun in this transaction'
            using errcode = 'insufficient_privilege';
    end if;
    select l.reason into why from public.gdpr_erasure_log l
    where l.id = erasure and l.organization_id = org;
    if why is null then
        raise exception 'erasure: unknown erasure' using errcode = 'insufficient_privilege';
    end if;
    select c.relname into tbl_name from pg_class c
    where c.oid = p_table and c.relnamespace = 'public'::regnamespace;
    if tbl_name is null or not exists (
        select 1 from public.gdpr_erasable_tables t where t.table_name = tbl_name
    ) then
        raise exception 'erasure: % is not an erasable table', p_table
            using errcode = 'insufficient_privilege';
    end if;
    if p_ids is null or cardinality(p_ids) = 0 then
        return 0;
    end if;
    -- Every id must be a row of this organization. Row-level security hides other
    -- organizations' rows even from this function, so "not found here" covers them.
    execute format(
        'select count(*) from %s where id = any($1) and organization_id = $2', p_table
    ) into own_rows using p_ids, org;
    if own_rows <> (select count(distinct x) from unnest(p_ids) as x) then
        raise exception 'erasure: rows that are not in this organization'
            using errcode = 'insufficient_privilege';
    end if;

    select (string_to_array(encode(t.tgargs, 'escape'), '\000'))[1] into entity
    from pg_trigger t
    where t.tgrelid = p_table and t.tgname = 'crm_track_changes';
    if entity is not null then
        perform set_config('crm.redaction', 'on', true);
        update public.record_events
            set old_value = case when old_value is null then null
                                 else '{"redacted": true}'::jsonb end,
                new_value = case when new_value is null then null
                                 else '{"redacted": true}'::jsonb end
            where organization_id = org and entity_type = entity and entity_id = any(p_ids)
              and (old_value is not null or new_value is not null);
        update public.audit_log
            set metadata = '{"redacted": true}'::jsonb
            where organization_id = org and target_type = entity and target_id = any(p_ids)
              and action not in ('gdpr.record_erased', 'gdpr.history_redacted', 'gdpr.erasure',
                                 'gdpr.erasure_replayed');
        perform set_config('crm.redaction', 'off', true);
    end if;

    foreach row_id in array p_ids loop
        if crm_hard_delete_for_erasure(p_table, org, row_id, 'gdpr:' || why) then
            deleted := deleted + 1;
        end if;
    end loop;
    return deleted;
end
$$;
revoke all on function crm_gdpr_delete_rows(regclass, uuid[]) from public;
grant execute on function crm_gdpr_delete_rows(regclass, uuid[]) to crm_app;

-- 6. Finish: store the counts on the log row of this transaction's erasure.
create function crm_gdpr_finish_erasure(p_counts jsonb) returns void
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    erasure uuid := nullif(current_setting('crm.gdpr_erasure', true), '')::uuid;
begin
    if erasure is null then
        raise exception 'erasure: no erasure was begun in this transaction'
            using errcode = 'insufficient_privilege';
    end if;
    update public.gdpr_erasure_log set counts = coalesce(p_counts, '{}')
    where id = erasure and organization_id = crm_current_org_id();
    perform set_config('crm.gdpr_erasure', '', true);
end
$$;
revoke all on function crm_gdpr_finish_erasure(jsonb) from public;
grant execute on function crm_gdpr_finish_erasure(jsonb) to crm_app;
