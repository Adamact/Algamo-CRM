-- Stored email (#77): only messages that involve an organization's own contacts or
-- companies, per organization. Org-scoped like every business table (FORCE RLS), soft
-- delete, history for flags and links (R4). The body is plain text only, never HTML.
-- Subjects and bodies are kept out of record_events (history holds flags and links).

-- 1. One row per email per organization, even when several members see it.
create table email_messages (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    -- internetMessageId, or `provider:{provider_message_id}` when it is missing.
    dedupe_key text not null constraint email_messages_dedupe_key check (length(dedupe_key) <= 1000),
    internet_message_id text,
    conversation_id text,
    direction text not null constraint email_messages_direction check (
        direction in ('inbound', 'outbound')
    ),
    subject text,
    body_preview text,
    body_text text constraint email_messages_body_length check (length(body_text) <= 100000),
    from_address text constraint email_messages_from_normalized check (
        from_address = lower(btrim(from_address))
    ),
    from_name text,
    sent_at timestamptz,
    received_at timestamptz,
    has_attachments boolean not null default false,
    -- Set by reply detection (#82).
    is_auto_reply boolean not null default false,
    is_bounce boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint email_messages_organization_id_id_key unique (organization_id, id),
    constraint email_messages_dedupe_key_key unique (organization_id, dedupe_key)
);

create index email_messages_conversation_idx
    on email_messages (organization_id, conversation_id) where conversation_id is not null;
create index email_messages_received_idx on email_messages (organization_id, received_at);

create trigger email_messages_set_updated_at before update on email_messages
    for each row execute function set_updated_at();
select crm_enable_org_rls('email_messages');
select crm_track_history(
    'email_messages', 'email_message', array['subject', 'body_preview', 'body_text']
);

-- 2. Where the organization's copy came from: one row per mailbox that saw it.
create table email_message_sources (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    email_message_id uuid not null,
    mail_account_id uuid not null references mail_accounts (id),
    user_id uuid not null references users (id),
    provider_message_id text not null,
    folder_id text not null,
    web_link text,
    -- Deleted in the mailbox (#76 `@removed`); the CRM copy stays (R4).
    source_removed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint email_message_sources_organization_id_id_key unique (organization_id, id),
    constraint email_message_sources_key
        unique (organization_id, mail_account_id, provider_message_id),
    constraint email_message_sources_message_fkey foreign key (organization_id, email_message_id)
        references email_messages (organization_id, id)
);

create index email_message_sources_message_idx
    on email_message_sources (organization_id, email_message_id);

create trigger email_message_sources_set_updated_at before update on email_message_sources
    for each row execute function set_updated_at();
select crm_enable_org_rls('email_message_sources');
select crm_track_history('email_message_sources', 'email_message_source');

-- 3. Who was on the email, and which contact, company or member each address is.
create table email_participants (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    email_message_id uuid not null,
    role text not null constraint email_participants_role check (role in ('from', 'to', 'cc', 'bcc')),
    address text not null constraint email_participants_address_normalized check (
        address = lower(btrim(address)) and address like '%_@_%'
    ),
    display_name text,
    contact_id uuid,
    company_id uuid,
    member_user_id uuid references users (id),
    matched_by text constraint email_participants_matched_by check (
        matched_by in ('contact', 'company_domain', 'conversation')
    ),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint email_participants_organization_id_id_key unique (organization_id, id),
    constraint email_participants_message_fkey foreign key (organization_id, email_message_id)
        references email_messages (organization_id, id),
    -- Links never leave the organization.
    constraint email_participants_contact_fkey foreign key (organization_id, contact_id)
        references people (organization_id, id),
    constraint email_participants_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id)
);

create index email_participants_message_idx
    on email_participants (organization_id, email_message_id);
create index email_participants_contact_idx on email_participants (organization_id, contact_id);
create index email_participants_company_idx on email_participants (organization_id, company_id);
create index email_participants_address_idx on email_participants (organization_id, address);

create trigger email_participants_set_updated_at before update on email_participants
    for each row execute function set_updated_at();
select crm_enable_org_rls('email_participants');
select crm_track_history('email_participants', 'email_participant', array['display_name']);
