-- Working days and follow-up rules per organization (#86). Runs as crm_owner.
-- Typed tables, so the database enforces the limits; the follow-up engine (#87) reads them
-- through crm.calendar.org_calendar and crm.follow_ups.settings. The time zone is the
-- organization's own (organizations.time_zone, Allmänt), not a second copy here.
--
-- The two settings tables hold one row per organization, created by the
-- organization-creation hook; an organization created before this migration reads the
-- defaults until its first save inserts the row (a GET never writes, #103).

create table org_calendar_settings (
    -- The organization's id: one row per organization, and the record its timeline hangs
    -- on (ranges and stop stages are child events keyed by organization_id).
    id uuid primary key,
    organization_id uuid not null references organizations (id) on delete restrict,
    -- ISO weekdays: 1 = Monday … 7 = Sunday.
    working_weekdays smallint[] not null default '{1,2,3,4,5}'
        constraint org_calendar_settings_weekdays check (
            cardinality(working_weekdays) between 1 and 7
            and working_weekdays <@ '{1,2,3,4,5,6,7}'::smallint[]
        ),
    -- {afton key: "working" | "non_working"}, validated against AFTON_KEYS by the service;
    -- keyed so new aftnar need no migration. History is diffed per key (afton_rules.julafton).
    afton_rules jsonb not null default '{
        "trettondagsafton": "working",
        "valborgsmassoafton": "working",
        "midsommarafton": "non_working",
        "allhelgonaafton": "working",
        "julafton": "non_working",
        "nyarsafton": "non_working"
    }'
        constraint org_calendar_settings_afton_rules check (jsonb_typeof(afton_rules) = 'object'),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint org_calendar_settings_organization_key unique (organization_id),
    constraint org_calendar_settings_id_is_organization check (id = organization_id)
);

create trigger org_calendar_settings_set_updated_at before update on org_calendar_settings
    for each row execute function set_updated_at();
select crm_enable_org_rls('org_calendar_settings');
select crm_track_history(
    'org_calendar_settings', 'calendar_settings', expand_jsonb => '{afton_rules}'
);

-- The organization's own closed periods ("Industrisemester", exam periods). Overlaps are
-- allowed (their union applies); past ranges stay as history.
create table org_non_working_days (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    start_date date not null,
    end_date date not null,
    label text not null
        constraint org_non_working_days_label check (length(btrim(label)) between 1 and 100),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint org_non_working_days_organization_id_id_key unique (organization_id, id),
    constraint org_non_working_days_order check (end_date >= start_date),
    constraint org_non_working_days_span check (end_date - start_date <= 92)
);

create index org_non_working_days_organization_start_idx
    on org_non_working_days (organization_id, start_date);

create trigger org_non_working_days_set_updated_at before update on org_non_working_days
    for each row execute function set_updated_at();
select crm_enable_org_rls('org_non_working_days');
select crm_track_history('org_non_working_days', 'non_working_range');

create table org_follow_up_settings (
    -- The organization's id: one row per organization, and the record its timeline hangs
    -- on (ranges and stop stages are child events keyed by organization_id).
    id uuid primary key,
    organization_id uuid not null references organizations (id) on delete restrict,
    -- Off: only manual reminders.
    auto_follow_up_enabled boolean not null default true,
    first_wait_working_days smallint not null default 4
        constraint org_follow_up_settings_first_wait check (first_wait_working_days between 1 and 30),
    next_wait_working_days smallint not null default 4
        constraint org_follow_up_settings_next_wait check (next_wait_working_days between 1 and 30),
    -- Follow-ups after the first outreach; after the last one a "final review" item (#87).
    max_attempts smallint not null default 3
        constraint org_follow_up_settings_max_attempts check (max_attempts between 1 and 10),
    -- company: a reply from any contact linked to the same company record counts. Email
    -- domains are never used (gmail.com, shared university domains).
    reply_scope text not null default 'company'
        constraint org_follow_up_settings_reply_scope check (reply_scope in ('person', 'company')),
    auto_create_for text not null default 'crm_outreach'
        constraint org_follow_up_settings_auto_create_for
            check (auto_create_for in ('crm_outreach', 'all_sent_to_contacts')),
    default_owner text not null default 'sender'
        constraint org_follow_up_settings_default_owner
            check (default_owner in ('sender', 'record_owner')),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint org_follow_up_settings_organization_key unique (organization_id),
    constraint org_follow_up_settings_id_is_organization check (id = organization_id)
);

create trigger org_follow_up_settings_set_updated_at before update on org_follow_up_settings
    for each row execute function set_updated_at();
select crm_enable_org_rls('org_follow_up_settings');
select crm_track_history('org_follow_up_settings', 'follow_up_settings');

-- Stages that end automatic follow-up. Won and lost stages always do and are never stored.
-- A removed stage is soft-deleted, so every addition and removal is in the history; a
-- deleted pipeline stage simply stops being listed (the service joins live stages only).
create table org_follow_up_stop_stages (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    stage_id uuid not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint org_follow_up_stop_stages_organization_id_id_key unique (organization_id, id),
    constraint org_follow_up_stop_stages_stage_fkey foreign key (organization_id, stage_id)
        references pipeline_stages (organization_id, id) on delete cascade
);

create unique index org_follow_up_stop_stages_stage_key
    on org_follow_up_stop_stages (organization_id, stage_id) where deleted_at is null;
create index org_follow_up_stop_stages_organization_deleted_at_idx
    on org_follow_up_stop_stages (organization_id, deleted_at);

create trigger org_follow_up_stop_stages_set_updated_at before update on org_follow_up_stop_stages
    for each row execute function set_updated_at();
select crm_enable_org_rls('org_follow_up_stop_stages');
select crm_track_history('org_follow_up_stop_stages', 'follow_up_stop_stage');
