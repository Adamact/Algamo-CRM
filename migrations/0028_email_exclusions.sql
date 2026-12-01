-- Addresses that are never synced (#78): a user's own list per organization, and an
-- organization-wide list kept by admins. Adding one purges what was already stored: a
-- deliberate privacy erasure (the GDPR exception R4 allows), done in batches by a definer
-- function that can only remove what that exclusion covers.

create table email_exclusions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    -- Null: the whole organization (admins only).
    user_id uuid references users (id),
    -- `namn@domän.se`, or `@domän.se` (also its subdomains); normalized like #77
    -- (lower case, IDN domains in ASCII).
    pattern text not null constraint email_exclusions_pattern check (
        pattern = lower(btrim(pattern))
        and length(pattern) <= 320
        and (pattern like '_%@_%.%' or pattern like '@_%.%')
    ),
    reason text constraint email_exclusions_reason check (length(reason) <= 500),
    -- The purge of what was already stored (`mail_purge` job).
    purge_status text not null default 'pending' constraint email_exclusions_purge_status check (
        purge_status in ('pending', 'running', 'done')
    ),
    purged_count int not null default 0,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint email_exclusions_organization_id_id_key unique (organization_id, id)
);

create unique index email_exclusions_pattern_key on email_exclusions (
    organization_id, coalesce(user_id, '00000000-0000-0000-0000-000000000000'), pattern
) where deleted_at is null;

create trigger email_exclusions_set_updated_at before update on email_exclusions
    for each row execute function set_updated_at();
select crm_enable_org_rls('email_exclusions');
-- Progress counters are bookkeeping, not history.
select crm_track_history(
    'email_exclusions', 'email_exclusion', array['purge_status', 'purged_count']
);

-- Does a normalized address fall under a pattern? `@exempel.test` covers `x@exempel.test`
-- and `x@lager.exempel.test`.
create function crm_mail_address_excluded(p_address text, p_pattern text) returns boolean
language sql immutable
set search_path = pg_catalog, public
as $$
    select case
        when left(p_pattern, 1) = '@' then
            p_address like '%' || p_pattern or p_address like '%.' || substr(p_pattern, 2)
        else p_address = p_pattern
    end
$$;

grant execute on function crm_mail_address_excluded(text, text) to crm_app;

-- Purge up to p_limit messages covered by one live exclusion of the current organization.
-- Personal exclusion: that user's sources go; a message (with its participants) goes only
-- when no source remains. Organization-wide: matching messages go entirely. Returns the
-- number of matching messages handled in this batch (0 when done); for a personal
-- exclusion that counts messages the user's mailbox no longer contributes.
create function crm_mail_purge_exclusion(p_exclusion_id uuid, p_limit int)
returns integer
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    rule record;
    batch uuid[];
    handled int;
begin
    select e.id, e.user_id, e.pattern into rule
    from public.email_exclusions e
    where e.id = p_exclusion_id
      and e.organization_id = crm_current_org_id()
      and e.deleted_at is null;
    if not found then
        raise exception 'no live exclusion % in this organization', p_exclusion_id;
    end if;

    select array_agg(id) into batch from (
        select m.id
        from public.email_messages m
        where m.organization_id = crm_current_org_id()
          and exists (
              select 1 from public.email_participants p
              where p.organization_id = m.organization_id and p.email_message_id = m.id
                and crm_mail_address_excluded(p.address, rule.pattern)
          )
          and (
              rule.user_id is null
              or exists (
                  select 1 from public.email_message_sources s
                  where s.organization_id = m.organization_id and s.email_message_id = m.id
                    and s.user_id = rule.user_id
              )
          )
        order by m.id
        limit greatest(least(p_limit, 1000), 1)
    ) chosen;
    if batch is null then
        return 0;
    end if;
    handled := array_length(batch, 1);

    perform set_config('crm.erasure', 'on', true);
    if rule.user_id is null then
        delete from public.email_message_sources
            where organization_id = crm_current_org_id() and email_message_id = any(batch);
    else
        delete from public.email_message_sources
            where organization_id = crm_current_org_id() and email_message_id = any(batch)
              and user_id = rule.user_id;
        -- Messages another member's mailbox still has stay.
        select array_agg(id) into batch from unnest(batch) as b(id)
        where not exists (
            select 1 from public.email_message_sources s
            where s.organization_id = crm_current_org_id() and s.email_message_id = b.id
        );
    end if;
    if batch is not null then
        delete from public.email_participants
            where organization_id = crm_current_org_id() and email_message_id = any(batch);
        delete from public.email_messages
            where organization_id = crm_current_org_id() and id = any(batch);
    end if;
    perform set_config('crm.erasure', 'off', true);
    return handled;
end
$$;

revoke execute on function crm_mail_purge_exclusion(uuid, int) from public;
grant execute on function crm_mail_purge_exclusion(uuid, int) to crm_app;
