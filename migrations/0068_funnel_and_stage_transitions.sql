-- Tratt (#98): the outreach funnel Kontaktade → Svarat → Möte → Offert → Kund on Översikt.
--
-- 1. pipeline_stages.funnel_step maps a stage to a step of the funnel. A deal that ever
--    entered a stage with step meeting (or a later step) counts in Möte, and so on; an
--    offert is still only a stage (R7).
-- 2. org_dashboard_settings: the name of the last step ("Kund", or "Sponsor" for a
--    sponsorship organization), one row per organization like the calendar settings.
-- 3. deal_stage_transitions: every stage a deal has ever entered, so a deal that went
--    Möte → Offert → Förlorad still counts in Möte and Offert. Append-only.

-- 1. The stage mapping. Several stages may map to the same step.
alter table pipeline_stages add column funnel_step text
    constraint pipeline_stages_funnel_step check (funnel_step in ('meeting', 'offer', 'won'));

-- Defaults by the templates' stage keys (crm.kunder.pipeline_templates): Möte bokat and
-- Demo genomförd, Möte/presentation → meeting; Offert skickad, Förslag skickat and
-- Förhandling → offer; every won stage (Vunnen, Avtal klart) → won. FORCE row-level
-- security binds the owner too: lift it for the update, and the history trigger stays
-- quiet (a default, not a member's change).
alter table pipeline_stages no force row level security;
alter table pipeline_stages disable trigger user;
update pipeline_stages set funnel_step = case
        when category = 'won' then 'won'
        when key in ('meeting_booked', 'demo_done', 'meeting') then 'meeting'
        when key in ('quote_sent', 'proposal_sent', 'negotiation') then 'offer'
    end
 where category = 'won'
    or key in ('meeting_booked', 'demo_done', 'meeting', 'quote_sent', 'proposal_sent',
               'negotiation');
alter table pipeline_stages enable trigger user;
alter table pipeline_stages force row level security;

-- 2. Översikt settings. The organization's id is the row's id, so its timeline hangs on
-- the organization (as org_calendar_settings, 0031). No row: the defaults.
create table org_dashboard_settings (
    id uuid primary key,
    organization_id uuid not null references organizations (id) on delete restrict,
    funnel_last_step_label text not null default 'Kund'
        constraint org_dashboard_settings_label_length
            check (length(btrim(funnel_last_step_label)) between 1 and 40),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint org_dashboard_settings_organization_key unique (organization_id),
    constraint org_dashboard_settings_id_is_organization check (id = organization_id)
);

create trigger org_dashboard_settings_set_updated_at before update on org_dashboard_settings
    for each row execute function set_updated_at();
select crm_enable_org_rls('org_dashboard_settings');
select crm_track_history('org_dashboard_settings', 'dashboard_settings');

-- 3. The stage transition log. Written by a trigger on deals in the same transaction as
-- every stage change, whoever makes it: the board and the record (#37), an import, a sent
-- quote (#119), a merge, an undo from the history. `crm backfill-stage-transitions` builds
-- the rows of earlier changes from the deals' field history (#18).
create table deal_stage_transitions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    deal_id uuid not null,
    -- Null when the deal was created in the stage.
    from_stage_id uuid,
    to_stage_id uuid not null,
    changed_at timestamptz not null default now(),
    changed_by_user_id uuid references users (id),
    constraint deal_stage_transitions_organization_id_id_key unique (organization_id, id),
    constraint deal_stage_transitions_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id),
    constraint deal_stage_transitions_from_fkey foreign key (organization_id, from_stage_id)
        references pipeline_stages (organization_id, id),
    constraint deal_stage_transitions_to_fkey foreign key (organization_id, to_stage_id)
        references pipeline_stages (organization_id, id)
);

create index deal_stage_transitions_to_stage_idx
    on deal_stage_transitions (organization_id, to_stage_id, changed_at);
create index deal_stage_transitions_deal_idx
    on deal_stage_transitions (organization_id, deal_id, changed_at);

select crm_enable_org_rls('deal_stage_transitions');
-- Append-only: the app inserts and reads, never changes or removes (an offboarding purge
-- empties it with the rest of the organization).
revoke update, delete, truncate on deal_stage_transitions from crm_app;
create trigger crm_block_hard_delete before delete on deal_stage_transitions
    for each row execute function crm_block_hard_delete();

-- SECURITY INVOKER, like the history trigger: the insert passes the RLS WITH CHECK, so a
-- transition is only ever written into the organization of the transaction. The actor is
-- the one the history records (app.user_id).
create function crm_log_deal_stage_transition() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    if TG_OP = 'UPDATE' and new.stage_id is not distinct from old.stage_id then
        return null;
    end if;
    insert into public.deal_stage_transitions
        (organization_id, deal_id, from_stage_id, to_stage_id, changed_by_user_id)
    values (
        new.organization_id,
        new.id,
        case when TG_OP = 'UPDATE' then old.stage_id end,
        new.stage_id,
        nullif(current_setting('app.user_id', true), '')::uuid
    );
    return null;
end
$$;

create trigger deals_log_stage_transition after insert or update of stage_id on deals
    for each row execute function crm_log_deal_stage_transition();
