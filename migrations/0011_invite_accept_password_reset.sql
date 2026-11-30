-- Joining through an invitation and admin-made password reset links (#25).
-- Runs as crm_owner.

-- "Gå med med Microsoft": an OAuth flow for an invitation. The invitation id (never the
-- link token) travels in the state row; the callback creates or links the user and joins.
alter table oauth_states drop constraint oauth_states_purpose_check;
alter table oauth_states add constraint oauth_states_purpose_check
    check (purpose in ('sign_in', 'connect_mailbox', 'invite'));
alter table oauth_states add column invitation_id uuid;

-- Single-use password reset links made by the platform admin with
-- `crm user-reset-link`; the CRM never emails them (R1). Only the SHA-256 of the token is
-- stored. Global (users are global), listed in GLOBAL_TABLES.
create table password_reset_tokens (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references users (id),
    token_hash bytea not null unique,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    used_at timestamptz
);

create index password_reset_tokens_user_id_idx on password_reset_tokens (user_id);

-- Used tokens are kept (consumed, not deleted) for accountability.
revoke delete on password_reset_tokens from crm_app;

-- The Microsoft callback knows the invitation by id (from its state row), never by token.
-- Same answer shape as crm_lookup_invitation (#24).
create function crm_invitation_by_id(p_invitation_id uuid)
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
    where i.id = p_invitation_id
$$;

revoke execute on function crm_invitation_by_id(uuid) from public;
grant execute on function crm_invitation_by_id(uuid) to crm_app;
