-- Follow-up templates per attempt (#92). Runs as crm_owner.
--
-- email_templates (#72) already has `attempt_number` and the partial unique index of one
-- default per (organization, purpose, coalesce(attempt_number, 0), language) among the
-- live templates, so the index stays as it is. This migration narrows the attempt number
-- to the follow-up settings' range (1 to 10, `max_attempts`) and to follow-up templates,
-- and gives every existing organization the six default follow-up templates.

-- 1. "Används för uppföljning nr": 1 to 10, and only on follow-up templates. The API
--    allowed 1 to 20 on any purpose before this, so the data step below first clears the
--    attempt number of every row outside the new range (after which a check would refuse
--    any update of such a row, a soft delete included), then the checks are added and
--    validated. The API answers 422 before the database does.
alter table email_templates drop constraint email_templates_attempt_number;

-- 2. Per organization (row-level security), as the system actor so the history records
--    each change: clear the attempt number of the rows outside the new rule. A default
--    that would then collide with another default for every attempt in its purpose and
--    language stops being the default (the one-default index); the existing default for
--    every attempt, or else the most recently changed one, stays.
--
--    Then the six defaults ("Uppföljning 1", "Uppföljning 2", "Sista uppföljning" in
--    Swedish and English) for every organization without a live follow-up template. The same
--    text as crm.follow_ups.templates.DEFAULT_TEMPLATES, which seeds new organizations.
--    Neutral text, no real names or addresses (R2). Inserted as the system actor, one
--    organization at a time (row-level security), so the history records "created".
do $$
declare
    org record;
begin
    perform set_config('app.actor_type', 'system', true);
    perform set_config('app.source', 'system', true);
    perform set_config('app.user_id', '', true);
    for org in select o.id from organizations o order by o.id loop
        perform set_config('app.org_id', org.id::text, true);
        with landing as (
            select t.id, t.attempt_number,
                   row_number() over (
                       partition by t.purpose, t.language
                       order by (t.attempt_number is null) desc, t.updated_at desc, t.id
                   ) as place
              from email_templates t
             where t.organization_id = org.id and t.is_default and t.deleted_at is null
               and (t.attempt_number is null or t.purpose <> 'follow_up'
                    or t.attempt_number not between 1 and 10)
        )
        update email_templates t set is_default = false
          from landing l
         where t.organization_id = org.id and t.id = l.id
           and l.place > 1 and l.attempt_number is not null;
        update email_templates t set attempt_number = null
         where t.organization_id = org.id and t.attempt_number is not null
           and (t.purpose <> 'follow_up' or t.attempt_number not between 1 and 10);
        if not exists (
            select 1 from email_templates t
            where t.organization_id = org.id and t.purpose = 'follow_up'
              and t.deleted_at is null
        ) then
            insert into email_templates
                (organization_id, name, purpose, attempt_number, language, subject, body,
                 is_default)
            values
                (org.id, 'Uppföljning 1', 'follow_up', 1, 'sv',
                 'Följer upp mitt tidigare mejl',
                 'Hej {kontakt.fornamn},

Jag ville följa upp mitt mejl från {uppfoljning.senaste_utskick_datum}. Har du haft möjlighet att titta på det?

Vänliga hälsningar
{avsandare.namn}',
                 true),
                (org.id, 'Uppföljning 2', 'follow_up', 2, 'sv',
                 'Följer upp igen',
                 'Hej {kontakt.fornamn},

Jag hör av mig igen angående mitt mejl från {uppfoljning.senaste_utskick_datum}. Passar det med ett kort samtal någon av de närmaste dagarna?

Vänliga hälsningar
{avsandare.namn}',
                 true),
                (org.id, 'Sista uppföljning', 'follow_up', 3, 'sv',
                 'En sista uppföljning',
                 'Hej {kontakt.fornamn},

Jag har hört av mig några gånger och vill inte tjata, så det här blir mitt sista mejl i frågan. Hör gärna av dig om det blir aktuellt längre fram.

Vänliga hälsningar
{avsandare.namn}',
                 true),
                (org.id, 'Follow-up 1', 'follow_up', 1, 'en',
                 'Following up on my earlier email',
                 'Hi {kontakt.fornamn},

I wanted to follow up on my email from {uppfoljning.senaste_utskick_datum}. Have you had a chance to look at it?

Best regards,
{avsandare.namn}',
                 true),
                (org.id, 'Follow-up 2', 'follow_up', 2, 'en',
                 'Following up again',
                 'Hi {kontakt.fornamn},

I am getting in touch again about my email from {uppfoljning.senaste_utskick_datum}. Would a short call in the next few days suit you?

Best regards,
{avsandare.namn}',
                 true),
                (org.id, 'Final follow-up', 'follow_up', 3, 'en',
                 'One last follow-up',
                 'Hi {kontakt.fornamn},

I have been in touch a few times and do not want to be a bother, so this will be my last email on the subject. Feel free to get in touch if it becomes relevant later on.

Best regards,
{avsandare.namn}',
                 true);
        end if;
    end loop;
    perform set_config('app.org_id', '', true);
    perform set_config('app.actor_type', '', true);
    perform set_config('app.source', '', true);
end
$$;

-- 3. The checks, validated against every row now that none is outside them.
alter table email_templates
    add constraint email_templates_attempt_number
        check (attempt_number between 1 and 10),
    add constraint email_templates_attempt_only_follow_up
        check (attempt_number is null or purpose = 'follow_up');
