-- The user's own UI language (#134, owner's decision 2026-12-10). Runs as crm_owner.
--
-- `users.locale` becomes the user's choice, null for "the organization's default". The
-- UI language resolves as user choice -> organizations.default_locale -> 'sv'. Nobody has
-- chosen yet (there was no way to), so every stored value is cleared.
alter table users alter column locale drop not null;
alter table users alter column locale drop default;
update users set locale = null where locale is not null;
