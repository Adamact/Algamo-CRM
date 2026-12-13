-- Sign in with Google and Gmail compose-window drafts (#124). Runs as crm_owner.
--
-- Google sign-in reuses the Microsoft sign-in tables (#7): its OAuth flows are rows in
-- oauth_states with their own purpose, its accounts are user_identities with provider
-- 'google' (tenant_id is the issuer, object_id Google's stable `sub`), and its sessions
-- are user_sessions with auth_method 'google'. No Google token is ever stored: sign-in asks
-- for `openid email profile` only and drops the access token (docs/adr/0004-gmail-scopes.md).

alter table oauth_states drop constraint oauth_states_purpose_check;
alter table oauth_states add constraint oauth_states_purpose_check
    check (purpose in ('sign_in', 'connect_mailbox', 'invite', 'connect_fortnox',
                       'google_sign_in'));

alter table user_identities drop constraint user_identities_provider_check;
alter table user_identities add constraint user_identities_provider_check
    check (provider in ('microsoft', 'google'));

alter table user_sessions drop constraint user_sessions_auth_method_check;
alter table user_sessions add constraint user_sessions_auth_method_check
    check (auth_method in ('password', 'microsoft', 'google', 'test'));

-- "Öppna i Gmail": a prepared email opened as a prefilled Gmail compose window. Like a
-- mailto link it needs no mailbox and no scope; the person sends it from Gmail (R1).
alter table email_drafts drop constraint email_drafts_open_method;
alter table email_drafts add constraint email_drafts_open_method check (
    open_method in ('outlook_web', 'gmail', 'eml', 'mailto', 'clipboard')
);

alter table membership_mail_preferences drop constraint membership_mail_preferences_open_method;
alter table membership_mail_preferences add constraint membership_mail_preferences_open_method
    check (default_open_method in ('outlook_web', 'gmail', 'eml', 'mailto'));

-- Google sign-in links a new account only through a pending invitation to the identity's
-- verified address (#124); there is no organization context yet. Same answer shape as
-- crm_invitation_by_id (#25), valid invitations only, newest first.
create function crm_pending_invitations_for_email(p_email text)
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
           'valid'::text
    from public.invitations i
    join public.organizations o on o.id = i.organization_id
    where i.email = p_email
      and i.revoked_at is null and i.deleted_at is null and i.accepted_at is null
      and i.expires_at > now() and o.archived_at is null
    order by i.created_at desc, i.id
$$;

revoke execute on function crm_pending_invitations_for_email(text) from public;
grant execute on function crm_pending_invitations_for_email(text) to crm_app;
