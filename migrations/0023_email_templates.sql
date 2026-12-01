-- Email templates (#72): org-scoped, plain-text subject and body with {variables}. The
-- CRM only renders them into drafts; the person sends from their own mail client (R1).
-- Runs as crm_owner. Field history (R4), soft delete and restore (#21).

create table email_templates (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint email_templates_name_length check (length(btrim(name)) between 1 and 100),
    purpose text not null
        constraint email_templates_purpose check (
            purpose in ('outreach', 'follow_up', 'reply', 'other')
        ),
    -- Null: any attempt. The follow-up epic (#92) uses 1, 2, ... for its attempts.
    attempt_number smallint
        constraint email_templates_attempt_number check (attempt_number between 1 and 20),
    language text not null default 'sv'
        constraint email_templates_language check (language in ('sv', 'en')),
    subject text not null
        constraint email_templates_subject_length check (length(subject) <= 200),
    body text not null
        constraint email_templates_body_length check (length(body) <= 5000),
    is_default boolean not null default false,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint email_templates_organization_id_id_key unique (organization_id, id)
);

-- One default per organization, purpose, attempt and language.
create unique index email_templates_one_default_key
    on email_templates (organization_id, purpose, coalesce(attempt_number, 0), language)
    where is_default and deleted_at is null;
create index email_templates_organization_idx
    on email_templates (organization_id, deleted_at, purpose);

create trigger email_templates_set_updated_at before update on email_templates
    for each row execute function set_updated_at();
select crm_enable_org_rls('email_templates');
select crm_track_history('email_templates', 'email_template');
