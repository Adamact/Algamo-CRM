-- System-defined values in the UI language (#134, part 3; owner's decision 2026-12-10).
-- Runs as crm_owner.
--
-- Stages, pipelines and select options seeded from a template get a `system_key` (e.g.
-- `stages.meeting_booked`, `options.company.status.lead`). The frontend shows such a row
-- through the translation `systemValues.<system_key>`, the stored name or label being the
-- fallback. New organizations only: existing rows keep their text exactly as typed, and
-- nothing is matched by name. Renaming a row clears its key, so a renamed stage or option
-- shows exactly as typed from then on.

alter table pipelines
    add column system_key text
        constraint pipelines_system_key check (system_key ~ '^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$');
alter table pipeline_stages
    add column system_key text
        constraint pipeline_stages_system_key check (system_key ~ '^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$');
alter table field_options
    add column system_key text
        constraint field_options_system_key check (system_key ~ '^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$');

-- A rename (the column named by the trigger's argument changes) drops the key.
create function crm_clear_system_key() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    if new.system_key is not null
       and to_jsonb(new) -> tg_argv[0] is distinct from to_jsonb(old) -> tg_argv[0] then
        new.system_key := null;
    end if;
    return new;
end
$$;

create trigger crm_clear_system_key before update of name on pipelines
    for each row execute function crm_clear_system_key('name');
create trigger crm_clear_system_key before update of name on pipeline_stages
    for each row execute function crm_clear_system_key('name');
create trigger crm_clear_system_key before update of label on field_options
    for each row execute function crm_clear_system_key('label');

-- The key is how a row is shown, not a change anyone made: no field history for it.
select crm_track_history('pipelines', 'pipeline', array['position', 'system_key']);
select crm_track_history('pipeline_stages', 'pipeline_stage', array['position', 'system_key']);
select crm_track_history('field_options', 'field_option', array['position', 'system_key']);
