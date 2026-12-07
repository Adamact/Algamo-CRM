-- Nästa uppföljning (#93): the earliest due date of a contact's or a deal's open,
-- non-deleted follow-ups, as a plain column so the record lists filter and sort on it like
-- any date field.
--
-- A trigger on follow_ups keeps it, in the same transaction as every change of a
-- follow-up, whoever makes it: the engine, the actions and their undo (#87, #91), the
-- recompute job, a merge and its undo (#62) and a GDPR erasure (#116). It is recomputed
-- from follow_ups each time, never adjusted step by step, and written only when it
-- changes.

alter table people add column next_follow_up_date date;
alter table deals add column next_follow_up_date date;

create index people_next_follow_up_idx on people (organization_id, next_follow_up_date);
create index deals_next_follow_up_idx on deals (organization_id, next_follow_up_date);

-- Not a field change of its own: the follow-up's history carries it (and the timeline
-- shows it). The other excluded columns stay as they were (0038, 0043).
select crm_track_history(
    'people', 'person',
    array['last_contacted_at', 'last_reply_at', 'last_activity_at', 'next_follow_up_date'],
    expand_jsonb => '{custom_fields}'
);
select crm_track_history(
    'deals', 'deal', array['position', 'next_follow_up_date'], expand_jsonb => '{custom_fields}'
);

-- Bookkeeping, like last_activity_at (0043): changing it alone leaves updated_at, the
-- stale-write token, alone, so snoozing a follow-up never makes a member's open edit of
-- the contact or the deal a conflict.
create or replace function crm_people_set_updated_at() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    -- search_vector is generated: it has no value yet in a BEFORE trigger's NEW.
    if (to_jsonb(new) - array['last_activity_at', 'next_follow_up_date', 'search_vector'])
       is distinct from
       (to_jsonb(old) - array['last_activity_at', 'next_follow_up_date', 'search_vector']) then
        new.updated_at := now();
    end if;
    return new;
end
$$;
create function crm_deals_set_updated_at() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    if (to_jsonb(new) - array['next_follow_up_date', 'search_vector'])
       is distinct from (to_jsonb(old) - array['next_follow_up_date', 'search_vector']) then
        new.updated_at := now();
    end if;
    return new;
end
$$;
drop trigger deals_set_updated_at on deals;
create trigger deals_set_updated_at before update on deals
    for each row execute function crm_deals_set_updated_at();

create function crm_refresh_next_follow_up(p_org uuid, p_contact uuid, p_deal uuid)
returns void
language sql
set search_path = pg_catalog, public
as $$
    update public.people p
       set next_follow_up_date = x.due
      from (select min(f.due_date) as due from public.follow_ups f
             where f.organization_id = p_org and f.contact_id = p_contact
               and f.status = 'open' and f.deleted_at is null) x
     where p_contact is not null and p.organization_id = p_org and p.id = p_contact
       and p.next_follow_up_date is distinct from x.due;
    update public.deals d
       set next_follow_up_date = x.due
      from (select min(f.due_date) as due from public.follow_ups f
             where f.organization_id = p_org and f.deal_id = p_deal
               and f.status = 'open' and f.deleted_at is null) x
     where p_deal is not null and d.organization_id = p_org and d.id = p_deal
       and d.next_follow_up_date is distinct from x.due;
$$;

-- The trigger runs as the caller (crm_app) under its org's row-level security, so it only
-- ever touches that organization's rows.
grant execute on function crm_refresh_next_follow_up(uuid, uuid, uuid) to crm_app;

create function crm_follow_ups_next_date()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    if tg_op = 'DELETE' then
        perform crm_refresh_next_follow_up(old.organization_id, old.contact_id, old.deal_id);
        return null;
    end if;
    -- A follow-up that moved to another contact or deal (a merge) leaves the old ones.
    if tg_op = 'UPDATE' and (old.contact_id is distinct from new.contact_id
                             or old.deal_id is distinct from new.deal_id) then
        perform crm_refresh_next_follow_up(old.organization_id, old.contact_id, old.deal_id);
    end if;
    perform crm_refresh_next_follow_up(new.organization_id, new.contact_id, new.deal_id);
    return null;
end
$$;

create trigger follow_ups_next_follow_up_date
    after insert or delete or update of status, due_date, deleted_at, contact_id, deal_id
    on follow_ups
    for each row execute function crm_follow_ups_next_date();

-- Backfill. FORCE row-level security binds the owner too (0036): lift it for the update,
-- and the user triggers (history, updated_at) stay quiet.
alter table people no force row level security;
alter table deals no force row level security;
alter table follow_ups no force row level security;
alter table people disable trigger user;
alter table deals disable trigger user;

update people p set next_follow_up_date = x.due
  from (select organization_id, contact_id, min(due_date) as due from follow_ups
         where status = 'open' and deleted_at is null and contact_id is not null
         group by organization_id, contact_id) x
 where p.organization_id = x.organization_id and p.id = x.contact_id;
update deals d set next_follow_up_date = x.due
  from (select organization_id, deal_id, min(due_date) as due from follow_ups
         where status = 'open' and deleted_at is null and deal_id is not null
         group by organization_id, deal_id) x
 where d.organization_id = x.organization_id and d.id = x.deal_id;

alter table people enable trigger user;
alter table deals enable trigger user;
alter table people force row level security;
alter table deals force row level security;
alter table follow_ups force row level security;
