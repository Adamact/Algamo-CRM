-- Outreach events and follow-ups (#87). Runs as crm_owner.
--
-- outreach_events: one row per contact an outreach reached or a reply came from. Send
-- detection (#81) and reply detection (#82) write the email rows; manual logging (#88)
-- writes the rest. The follow-up engine (crm.follow_ups.engine) reads it. The table has
-- the shape #81 documents plus the engine's columns; whichever of #81 and #87 lands
-- second reuses it. Append-only apart from voiding and the engine's two markers.
--
-- follow_ups: what falls due when no reply arrives (R8: the CRM prepares, a person sends).
-- At most one open automatic follow-up per contact (the partial unique index below).

create table outreach_events (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    contact_id uuid not null,
    -- The contact's company when the event happened.
    company_id uuid,
    deal_id uuid,
    -- The member who sent or received; null when unknown.
    user_id uuid,
    type text not null constraint outreach_events_type check (
        type in ('sent', 'received', 'reply', 'auto_reply', 'bounce')
    ),
    channel text not null default 'email' constraint outreach_events_channel check (
        channel in ('email', 'phone', 'linkedin', 'other')
    ),
    -- Only for sent events: a Cc recipient is recorded but starts no follow-up.
    recipient_role text constraint outreach_events_recipient_role check (
        recipient_role in ('to', 'cc')
    ),
    occurred_at timestamptz not null,
    -- graph: found by mailbox sync; manual: entered or marked by a member; import.
    source text not null constraint outreach_events_source check (
        source in ('graph', 'manual', 'import')
    ),
    email_message_id uuid,
    -- Null with source 'graph': sent directly from Outlook, without a CRM draft.
    email_draft_id uuid,
    -- internetMessageId and conversationId of the message.
    external_ref text constraint outreach_events_external_ref_length
        check (length(external_ref) <= 1000),
    thread_key text constraint outreach_events_thread_key_length
        check (length(thread_key) <= 1000),
    subject text constraint outreach_events_subject_length check (length(subject) <= 200),
    -- The follow-up this outreach was the answer to (set when the event is recorded).
    fulfilled_follow_up_id uuid,
    -- Voiding is the soft delete of this table: a voided event is ignored by the engine
    -- and by every metric. Only manual events can be voided.
    voided_at timestamptz,
    voided_by_user_id uuid references users (id),
    void_reason text constraint outreach_events_void_reason_length
        check (length(void_reason) <= 500),
    -- Set once the engine has applied the event (idempotency; the safety-net job of #88).
    follow_up_processed_at timestamptz,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint outreach_events_organization_id_id_key unique (organization_id, id),
    constraint outreach_events_role_only_for_sent check (
        recipient_role is null or type = 'sent'
    ),
    constraint outreach_events_void_check check (
        voided_at is not null or (voided_by_user_id is null and void_reason is null)
    ),
    constraint outreach_events_contact_fkey foreign key (organization_id, contact_id)
        references people (organization_id, id),
    constraint outreach_events_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id),
    constraint outreach_events_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id),
    constraint outreach_events_user_fkey foreign key (organization_id, user_id)
        references memberships (organization_id, user_id),
    -- A purged or erased message, or an erased draft, takes only the link with it.
    constraint outreach_events_message_fkey foreign key (organization_id, email_message_id)
        references email_messages (organization_id, id) on delete set null (email_message_id),
    constraint outreach_events_draft_fkey foreign key (organization_id, email_draft_id)
        references email_drafts (organization_id, id) on delete set null (email_draft_id)
);

-- One event per message, contact and type, however many detection paths find it.
create unique index outreach_events_external_ref_key
    on outreach_events (organization_id, source, external_ref, contact_id, type)
    where external_ref is not null;
create unique index outreach_events_draft_key
    on outreach_events (organization_id, email_draft_id, contact_id, type)
    where email_draft_id is not null and voided_at is null;
create index outreach_events_contact_idx
    on outreach_events (organization_id, contact_id, occurred_at);
create index outreach_events_type_idx on outreach_events (organization_id, type, occurred_at);
create index outreach_events_company_idx on outreach_events (organization_id, company_id)
    where company_id is not null;
create index outreach_events_unprocessed_idx on outreach_events (organization_id, occurred_at)
    where follow_up_processed_at is null and voided_at is null;

create trigger outreach_events_set_updated_at before update on outreach_events
    for each row execute function set_updated_at();
select crm_enable_org_rls('outreach_events');
-- History for voiding; never the subject or the message references.
select crm_track_history(
    'outreach_events',
    'outreach_event',
    array[
        'contact_id', 'company_id', 'deal_id', 'user_id', 'email_message_id',
        'email_draft_id', 'external_ref', 'thread_key', 'subject', 'follow_up_processed_at'
    ]
);

create table follow_ups (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    contact_id uuid,
    -- The contact's company when the follow-up was created.
    company_id uuid,
    deal_id uuid,
    -- no_reply: an automatic attempt; final_review: the attempts are used up and a person
    -- decides whether to close or continue; manual: created by a member.
    kind text not null constraint follow_ups_kind check (
        kind in ('no_reply', 'final_review', 'manual')
    ),
    attempt_number smallint constraint follow_ups_attempt_number check (attempt_number >= 1),
    due_date date not null,
    original_due_date date not null,
    status text not null default 'open' constraint follow_ups_status check (
        status in ('open', 'done', 'replied', 'skipped', 'cancelled')
    ),
    resolution text constraint follow_ups_resolution check (
        resolution in (
            'sent', 'manual_done', 'replied', 'skipped', 'stage_reached', 'do_not_contact',
            'closed_no_reply', 'cancelled_by_user'
        )
    ),
    trigger_event_id uuid,
    manually_rescheduled boolean not null default false,
    snooze_count smallint not null default 0
        constraint follow_ups_snooze_count check (snooze_count >= 0),
    needs_recompute boolean not null default false,
    last_signal text constraint follow_ups_last_signal check (
        last_signal in ('auto_reply', 'bounce')
    ),
    last_signal_at timestamptz,
    note text constraint follow_ups_note_length check (length(note) <= 2000),
    completed_at timestamptz,
    completed_by_user_id uuid references users (id),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint follow_ups_organization_id_id_key unique (organization_id, id),
    constraint follow_ups_target check (contact_id is not null or deal_id is not null),
    constraint follow_ups_open_has_no_resolution check ((status = 'open') = (resolution is null)),
    constraint follow_ups_contact_fkey foreign key (organization_id, contact_id)
        references people (organization_id, id),
    constraint follow_ups_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id),
    constraint follow_ups_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id),
    -- A voided manual event stays; an erased one takes only the link with it.
    constraint follow_ups_trigger_event_fkey foreign key (organization_id, trigger_event_id)
        references outreach_events (organization_id, id) on delete set null (trigger_event_id)
);

select crm_add_owner_column('follow_ups', 'owner_user_id');
alter table follow_ups alter column owner_user_id set not null;

-- The rule the engine relies on under concurrency: one open automatic follow-up per contact.
create unique index follow_ups_open_automatic_key on follow_ups (organization_id, contact_id)
    where status = 'open' and kind in ('no_reply', 'final_review') and deleted_at is null;
create index follow_ups_owner_status_due_idx
    on follow_ups (organization_id, owner_user_id, status, due_date);
create index follow_ups_contact_idx on follow_ups (organization_id, contact_id);
create index follow_ups_deal_idx on follow_ups (organization_id, deal_id)
    where deal_id is not null;
create index follow_ups_organization_id_deleted_at_idx on follow_ups (organization_id, deleted_at);

create trigger follow_ups_set_updated_at before update on follow_ups
    for each row execute function set_updated_at();
select crm_enable_org_rls('follow_ups');
select crm_track_history('follow_ups', 'follow_up');

alter table outreach_events
    add constraint outreach_events_fulfilled_follow_up_fkey
        foreign key (organization_id, fulfilled_follow_up_id)
        references follow_ups (organization_id, id) on delete set null (fulfilled_follow_up_id);

-- A prepared draft knows which follow-up it answers (#89, #92).
alter table email_drafts
    add column follow_up_id uuid,
    add constraint email_drafts_follow_up_fkey foreign key (organization_id, follow_up_id)
        references follow_ups (organization_id, id) on delete set null (follow_up_id);
create index email_drafts_follow_up_idx on email_drafts (organization_id, follow_up_id)
    where follow_up_id is not null;

-- A permanent erasure of the contact (#116) removes their follow-ups and outreach events.
insert into gdpr_erasable_tables (table_name) values ('follow_ups'), ('outreach_events');
