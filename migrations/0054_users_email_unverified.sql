-- Accounts whose email address nobody has proven (security review 2026-12-06, finding 2).
-- Runs as crm_owner.
--
-- "Skapa konto" on an invitation creates a password account for the invitation's address,
-- and the only proof is the link, which the inviting admin also holds. Such an account is
-- marked unverified. When the verified Microsoft owner of that address later signs in, the
-- Microsoft owner wins: the password is cleared and every session revoked (see
-- crm.auth.identities), so an admin who pre-created the account loses it.
--
-- Accounts made by the operator (`crm user-create`) or from a verified Microsoft email are
-- verified, which is the default.

-- `if not exists`: production applied this file as 0050 before #91 took that number.
alter table users add column if not exists email_unverified boolean not null default false;

-- Backfill: a password account created at most 10 minutes before an invitation it accepted,
-- with no Microsoft identity that proved its address, came from "Skapa konto".
update users u
set email_unverified = true
where u.password_hash is not null
  and exists (
      select 1 from invitations i
      where i.accepted_by_user_id = u.id
        and i.accepted_at between u.created_at and u.created_at + interval '10 minutes'
  )
  and not exists (
      select 1 from user_identities ui
      where ui.user_id = u.id and lower(ui.email_at_link) = u.email
  );
