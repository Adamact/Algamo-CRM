-- "Möte bokat" from the calendar (#128). Runs as crm_owner.
--
-- When calendar sync (#127) sees a new meeting with a contact, the contact's open deals in
-- a stage before "Möte bokat" get a suggestion to move there, or move at once ("Flytta
-- automatiskt" with exactly one such deal). One row per deal and meeting, whoever synced
-- it: three members with the same meeting make one suggestion or one move.

create table stage_suggestions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    deal_id uuid not null,
    suggested_stage_id uuid not null,
    -- What suggested it: a calendar meeting, by its iCalUId (the same in every mailbox).
    source_type text not null constraint stage_suggestions_source_type
        check (source_type in ('calendar_event')),
    source_key text not null constraint stage_suggestions_source_key
        check (char_length(source_key) between 1 and 1024),
    -- The meeting's time, for "Möte bokat {datum}" (the event row may go later).
    meeting_starts_at timestamptz not null,
    -- pending: waiting for a member; accepted: moved (decided_by_user_id null: moved
    -- automatically); dismissed: "Ignorera"; expired: moved meanwhile or meeting cancelled.
    status text not null default 'pending' constraint stage_suggestions_status
        check (status in ('pending', 'accepted', 'dismissed', 'expired')),
    reason text constraint stage_suggestions_reason
        check (reason in ('auto', 'already_moved', 'meeting_cancelled')),
    decided_by_user_id uuid references users (id),
    decided_at timestamptz,
    -- A moved deal whose meeting was cancelled afterwards: shown until a member has seen it
    -- ("Mötet ... ställdes in"); the deal is never moved back.
    meeting_cancelled_at timestamptz,
    notice_dismissed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    -- Never set by the CRM today (R4): a row stays, whatever became of it, so the same
    -- meeting never suggests the same deal twice.
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint stage_suggestions_org_id_key unique (organization_id, id),
    constraint stage_suggestions_once unique (organization_id, deal_id, source_type, source_key),
    constraint stage_suggestions_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id),
    constraint stage_suggestions_stage_fkey foreign key (organization_id, suggested_stage_id)
        references pipeline_stages (organization_id, id),
    constraint stage_suggestions_decided check (
        (status = 'pending') = (decided_at is null)
    )
);

create index stage_suggestions_pending_idx on stage_suggestions (organization_id, status)
    where status = 'pending';
create index stage_suggestions_deal_idx on stage_suggestions (organization_id, deal_id);
create index stage_suggestions_source_idx
    on stage_suggestions (organization_id, source_type, source_key);
create trigger stage_suggestions_set_updated_at before update on stage_suggestions
    for each row execute function set_updated_at();
select crm_enable_org_rls('stage_suggestions');
select crm_track_history('stage_suggestions', 'stage_suggestion');

-- A booked meeting closes the contact's open automatic follow-ups (R8).
alter table follow_ups drop constraint follow_ups_resolution;
alter table follow_ups add constraint follow_ups_resolution check (
    resolution in (
        'sent', 'manual_done', 'replied', 'skipped', 'stage_reached', 'do_not_contact',
        'closed_no_reply', 'cancelled_by_user', 'quote_closed', 'meeting_booked'
    )
);
