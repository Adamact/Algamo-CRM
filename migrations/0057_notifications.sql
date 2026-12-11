-- In-app notifications (#96): what needs a member's attention, shown only inside the CRM.
-- The CRM never sends email (R1), and it sends no notification email, SMS or push either.
--
-- notifications             one row per notification and recipient. The text is rendered
--                           from `type` + `params` through i18n when it is shown, and the
--                           names of the record and the actor are read then too, so a
--                           rename, a deletion or a GDPR erasure needs no scrubbing here:
--                           `params` holds counts only.
-- notification_preferences  a member's choice per type in one organization; a member
--                           without a row gets every type. Changes write field history.

create table notifications (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    recipient_user_id uuid not null references users (id),
    type text not null
        constraint notifications_type check (
            type in (
                'task_assigned', 'task_due', 'reply_received', 'follow_ups_reassigned',
                'final_review_due', 'daily_summary'
            )
        ),
    params jsonb not null default '{}'::jsonb
        constraint notifications_params_object check (jsonb_typeof(params) = 'object'),
    -- A path inside the organization ("/follow-ups", "/people/<id>"); the app puts it under
    -- /o/<slug>. Never an absolute or protocol-relative URL.
    link_path text not null
        constraint notifications_link_path check (
            left(link_path, 1) = '/'
            and left(link_path, 2) <> '//'
            and strpos(link_path, chr(92)) = 0
            and link_path !~ '[[:cntrl:][:space:]]'
            and length(link_path) <= 500
        ),
    entity_type text
        constraint notifications_entity_type check (
            entity_type in ('company', 'person', 'deal', 'task')
        ),
    entity_id uuid,
    actor_user_id uuid references users (id),
    -- "summary:2026-12-03": the same notification is never made twice for a recipient,
    -- also when two job runs overlap.
    dedupe_key text,
    read_at timestamptz,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    -- Soft delete (#21); nothing deletes notifications yet (kept and paginated).
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint notifications_entity_pair check ((entity_type is null) = (entity_id is null)),
    constraint notifications_organization_id_id_key unique (organization_id, id),
    constraint notifications_dedupe_key unique (organization_id, recipient_user_id, dedupe_key)
);

create index notifications_recipient_idx
    on notifications (organization_id, recipient_user_id, read_at, created_at desc);
create index notifications_organization_id_deleted_at_idx
    on notifications (organization_id, deleted_at);
create trigger notifications_set_updated_at before update on notifications
    for each row execute function set_updated_at();
select crm_enable_org_rls('notifications');
select crm_track_history('notifications', 'notification');

create table notification_preferences (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    user_id uuid not null references users (id),
    type text not null
        constraint notification_preferences_type check (
            type in (
                'task_assigned', 'task_due', 'reply_received', 'follow_ups_reassigned',
                'final_review_due', 'daily_summary'
            )
        ),
    enabled boolean not null default true,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint notification_preferences_organization_id_id_key unique (organization_id, id),
    constraint notification_preferences_member_type_key unique (organization_id, user_id, type)
);

create trigger notification_preferences_set_updated_at
    before update on notification_preferences
    for each row execute function set_updated_at();
select crm_enable_org_rls('notification_preferences');
select crm_track_history('notification_preferences', 'notification_preference');

-- The date-based notifications are made once per organization and working day: the first
-- run after 07:00 local time adds this row in the same transaction, and later runs that day
-- skip the organization. So a task created at 14:00 and due today gives no "morning"
-- notification in the afternoon. Job bookkeeping, not business data.
create table notification_daily_runs (
    organization_id uuid not null references organizations (id),
    run_date date not null,
    created_at timestamptz not null default now(),
    primary key (organization_id, run_date)
);

create trigger crm_block_hard_delete before delete on notification_daily_runs
    for each row execute function crm_block_hard_delete();
revoke delete on notification_daily_runs from crm_app;
select crm_enable_org_rls('notification_daily_runs');
