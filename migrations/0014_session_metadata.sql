-- Session metadata and progressive login lockout (#107). Runs as crm_owner.

-- Where and why: the IP prefix (/24 IPv4, /48 IPv6; never the full address) for the
-- "Aktiva sessioner" list, and why a session ended.
alter table user_sessions
    add column ip_prefix text constraint user_sessions_ip_prefix_length
        check (char_length(ip_prefix) <= 64),
    add column revoked_reason text constraint user_sessions_revoked_reason check (
        revoked_reason in (
            'logout', 'self', 'self_others', 'password_changed', 'operator', 'deactivated'
        )
    );

-- The active sessions of one user, newest activity first.
create index user_sessions_user_active_idx
    on user_sessions (user_id, last_seen_at desc) where revoked_at is null;

-- Progressive lockout per account key: HMAC of the normalized email (never the email),
-- so unknown addresses are locked exactly like real ones. Kept in Postgres, not Redis:
-- signing in must keep working when Redis is down.
create table auth_login_locks (
    email_hash bytea primary key,
    -- How many lockouts in a row; the next lock lasts 15 min * 2^(lockouts - 1), at most 4 h.
    lockouts int not null default 0 constraint auth_login_locks_lockouts check (lockouts >= 0),
    locked_until timestamptz,
    updated_at timestamptz not null default now()
);

-- A successful sign-in clears the account's lock (crm.auth.throttle.record_success).
grant delete on auth_login_locks to crm_app;
