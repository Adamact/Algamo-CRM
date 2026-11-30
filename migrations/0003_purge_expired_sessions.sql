-- Housekeeping for user_sessions (#14). The app role has no DELETE on user_sessions
-- (#8: sessions are revoked, never deleted by the app). The worker's hourly cleanup_auth
-- job removes sessions that expired long ago through this function instead. It runs as
-- crm_owner and can only delete sessions whose expiry lies more than 30 days in the past,
-- whatever cut-off the caller passes, so it cannot be used to sign anyone out.

create function purge_expired_sessions(expired_before timestamptz) returns bigint
    language sql
    security definer
    set search_path = pg_catalog, pg_temp
as $$
    with deleted as (
        delete from public.user_sessions
        where expires_at < least(expired_before, now() - interval '30 days')
        returning 1
    )
    select count(*) from deleted;
$$;

revoke all on function purge_expired_sessions(timestamptz) from public;
grant execute on function purge_expired_sessions(timestamptz) to crm_app;
