-- The offert status workflow, new versions and expiry reminders (#121). Runs as crm_owner.
--
-- 1. A quote's expiry reminder is a follow-up of kind `quote_expiry` in "Följ upp idag"
--    (#90). It names its quote and the `valid_until` it reminds about: at most one per
--    quote and date, whatever became of it (done, cancelled), so the daily job never
--    makes a second one for the same date. A new date (the quote re-sent later) is a new
--    reminder. When the quote no longer awaits an answer the reminder is cancelled with
--    the resolution `quote_closed`.
alter table follow_ups drop constraint follow_ups_kind;
alter table follow_ups add constraint follow_ups_kind check (
    kind in ('no_reply', 'final_review', 'manual', 'quote_expiry')
);
alter table follow_ups drop constraint follow_ups_resolution;
alter table follow_ups add constraint follow_ups_resolution check (
    resolution in (
        'sent', 'manual_done', 'replied', 'skipped', 'stage_reached', 'do_not_contact',
        'closed_no_reply', 'cancelled_by_user', 'quote_closed'
    )
);
alter table follow_ups
    add column quote_id uuid,
    add column quote_valid_until date,
    add constraint follow_ups_quote_fkey foreign key (organization_id, quote_id)
        references quotes (organization_id, id),
    add constraint follow_ups_quote_reminder check (
        (kind = 'quote_expiry') = (quote_id is not null and quote_valid_until is not null)
    );
create unique index follow_ups_quote_reminder_key
    on follow_ups (organization_id, quote_id, quote_valid_until)
    where kind = 'quote_expiry';

-- 2. "Ersatt av" (#121): the quote that names this one as the one it replaces.
create index quotes_organization_supersedes_idx on quotes (organization_id, supersedes_quote_id)
    where supersedes_quote_id is not null;

-- 3. "Förbered e-post" on a quote: the draft knows its quote, so the quote's Historik shows
--    that a draft was prepared (never that anything was sent, R1).
alter table email_drafts
    add column quote_id uuid,
    add constraint email_drafts_quote_fkey foreign key (organization_id, quote_id)
        references quotes (organization_id, id) on delete set null (quote_id);
create index email_drafts_quote_idx on email_drafts (organization_id, quote_id)
    where quote_id is not null;

-- 4. Two template purposes: "Offert" (the draft of a quote) and "Påminnelse om offert"
--    (the expiry reminder's draft). Then the defaults in Swedish and English for every
--    organization without a live template of the purpose: the same text as
--    crm.kunder.quote_templates.DEFAULT_TEMPLATES, which seeds new organizations. Neutral
--    text, no real names or addresses (R2). Inserted as the system actor, one organization
--    at a time (row-level security), so the history records "created".
alter table email_templates drop constraint email_templates_purpose;
alter table email_templates add constraint email_templates_purpose check (
    purpose in ('outreach', 'follow_up', 'reply', 'other', 'quote', 'quote_reminder')
);

do $$
declare
    org record;
begin
    perform set_config('app.actor_type', 'system', true);
    perform set_config('app.source', 'system', true);
    perform set_config('app.user_id', '', true);
    for org in select o.id from organizations o order by o.id loop
        perform set_config('app.org_id', org.id::text, true);
        if not exists (
            select 1 from email_templates t
            where t.organization_id = org.id and t.purpose = 'quote' and t.deleted_at is null
        ) then
            insert into email_templates
                (organization_id, name, purpose, language, subject, body, is_default)
            values
                (org.id, 'Offert', 'quote', 'sv',
                 'Offert {offert.nummer} – {offert.rubrik}',
                 'Hej {kontakt.fornamn},

Här kommer vår offert {offert.nummer}, {offert.rubrik}. Den gäller till och med {offert.giltig_till}.

Hör gärna av dig om du har frågor.

Vänliga hälsningar
{avsandare.namn}',
                 true),
                (org.id, 'Quote', 'quote', 'en',
                 'Quote {offert.nummer} – {offert.rubrik}',
                 'Hi {kontakt.fornamn},

Here is our quote {offert.nummer}, {offert.rubrik}. It is valid until {offert.giltig_till}.

Feel free to get in touch if you have any questions.

Best regards,
{avsandare.namn}',
                 true);
        end if;
        if not exists (
            select 1 from email_templates t
            where t.organization_id = org.id and t.purpose = 'quote_reminder'
              and t.deleted_at is null
        ) then
            insert into email_templates
                (organization_id, name, purpose, language, subject, body, is_default)
            values
                (org.id, 'Påminnelse om offert', 'quote_reminder', 'sv',
                 'Påminnelse: offert {offert.nummer}',
                 'Hej {kontakt.fornamn},

Jag vill påminna om vår offert {offert.nummer}, som gäller till och med {offert.giltig_till}. Har du haft möjlighet att titta på den?

Vänliga hälsningar
{avsandare.namn}',
                 true),
                (org.id, 'Quote reminder', 'quote_reminder', 'en',
                 'Reminder: quote {offert.nummer}',
                 'Hi {kontakt.fornamn},

I would like to remind you of our quote {offert.nummer}, which is valid until {offert.giltig_till}. Have you had a chance to look at it?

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
