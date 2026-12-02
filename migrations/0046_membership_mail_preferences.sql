-- "Öppna utkast i" (#75): how a member prefers to open a prepared email in one
-- organization (Outlook on the web, an .eml file for desktop Outlook, or a mailto link).
-- One row per organization and member; org-scoped (FORCE RLS), with field history for
-- the choice (R4). Runs as crm_owner. Docs: docs/email/drafts.md.

create table membership_mail_preferences (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    user_id uuid not null references users (id),
    default_open_method text not null
        constraint membership_mail_preferences_open_method check (
            default_open_method in ('outlook_web', 'eml', 'mailto')
        ),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint membership_mail_preferences_organization_id_id_key unique (organization_id, id),
    constraint membership_mail_preferences_member_key unique (organization_id, user_id)
);

create trigger membership_mail_preferences_set_updated_at
    before update on membership_mail_preferences
    for each row execute function set_updated_at();
select crm_enable_org_rls('membership_mail_preferences');
select crm_track_history('membership_mail_preferences', 'membership_mail_preference');
