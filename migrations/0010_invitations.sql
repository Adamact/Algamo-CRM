-- Invitation links (#24). The CRM never sends email (R1): an admin copies the link or
-- opens a prefilled message in their own mail client. Runs as crm_owner.

create table invitations (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    -- Normalized with crm.core.text.normalize_email.
    email text not null,
    role text not null
        constraint invitations_role check (role in ('owner', 'admin', 'member', 'read_only')),
    message text constraint invitations_message_length check (char_length(message) <= 500),
    -- SHA-256 of the link token; the token itself is never stored or logged.
    token_hash bytea not null unique,
    require_email_match boolean not null default true,
    expires_at timestamptz not null default now() + interval '14 days',
    accepted_at timestamptz,
    accepted_by_user_id uuid references users (id),
    revoked_at timestamptz,
    revoked_by_user_id uuid references users (id),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint invitations_organization_id_id_key unique (organization_id, id)
);

create index invitations_organization_id_deleted_at_idx
    on invitations (organization_id, deleted_at);

-- One pending invitation per address and organization.
create unique index invitations_organization_id_email_pending_key
    on invitations (organization_id, email)
    where accepted_at is null and revoked_at is null and deleted_at is null;

create trigger invitations_set_updated_at before update on invitations
    for each row execute function set_updated_at();

select crm_enable_org_rls('invitations');
select crm_track_history('invitations', 'invitation', exclude => '{token_hash}');

-- FORCE binds the owner too; the lookup below runs as the owner before any organization
-- context exists, so the owner may read invitations.
create policy invitations_lookup_by_owner on invitations for select to crm_owner
    using (true);

-- Resolve an invitation link (#25) before the visitor has any organization context.
-- Returns only what the join page needs, with a computed state.
create function crm_lookup_invitation(p_token_hash bytea)
returns table (
    invitation_id uuid,
    organization_id uuid,
    organization_name text,
    organization_slug text,
    role text,
    email text,
    require_email_match boolean,
    state text
)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select i.id, o.id, o.name::text, o.slug, i.role, i.email, i.require_email_match,
           case
               when i.revoked_at is not null or i.deleted_at is not null then 'revoked'
               when i.accepted_at is not null then 'accepted'
               when i.expires_at <= now() or o.archived_at is not null then 'expired'
               else 'valid'
           end
    from public.invitations i
    join public.organizations o on o.id = i.organization_id
    where i.token_hash = p_token_hash
$$;

revoke execute on function crm_lookup_invitation(bytea) from public;
grant execute on function crm_lookup_invitation(bytea) to crm_app;
