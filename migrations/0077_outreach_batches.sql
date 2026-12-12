-- Utskick (#144): one personal Outlook draft per contact, prepared in bulk. Runs as crm_owner.
--
-- A batch is a snapshot: the recipients (a selection or a saved view, resolved once), the
-- text (a template's or the member's own) and each recipient's rendered email. The member
-- reviews every email ("Förhandsgranska"), then a worker job creates the drafts one at a
-- time in the member's own mailbox, in the Outlook folder "CRM-utskick". Nothing is sent:
-- the member opens and sends each draft (R1). The drafts are ordinary `email_drafts` rows,
-- so send detection (#81), reply detection (#82) and follow-ups work as for one draft.

create table outreach_batches (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    name text not null
        constraint outreach_batches_name_length check (char_length(name) between 1 and 200),
    template_id uuid,
    -- The text the items were rendered from: the template's at preview time, or the
    -- member's own ("Skriv eget").
    subject text not null
        constraint outreach_batches_subject_length check (char_length(subject) between 1 and 255),
    body text not null
        constraint outreach_batches_body_length check (char_length(body) between 1 and 20000),
    source text not null
        constraint outreach_batches_source check (source in ('selection', 'saved_view')),
    saved_view_id uuid,
    status text not null default 'preview'
        constraint outreach_batches_status check (status in (
            'preview', 'queued', 'running', 'completed', 'completed_with_errors', 'cancelled'
        )),
    -- The mailbox the drafts go to, fixed when the batch starts.
    mail_account_id uuid references mail_accounts (id),
    folder_id text,
    counts jsonb not null default '{}'::jsonb,
    started_at timestamptz,
    finished_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid not null references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint outreach_batches_org_id_key unique (organization_id, id),
    constraint outreach_batches_template_fkey foreign key (organization_id, template_id)
        references email_templates (organization_id, id) on delete set null (template_id),
    constraint outreach_batches_saved_view_fkey foreign key (organization_id, saved_view_id)
        references saved_views (organization_id, id) on delete set null (saved_view_id)
);

create index outreach_batches_org_created_idx
    on outreach_batches (organization_id, created_at desc, id desc);
create index outreach_batches_active_idx on outreach_batches (status)
    where status in ('queued', 'running');
create trigger outreach_batches_set_updated_at before update on outreach_batches
    for each row execute function set_updated_at();
select crm_enable_org_rls('outreach_batches');
-- The counts change with every draft: the report shows them, the history does not.
select crm_track_history('outreach_batches', 'outreach_batch', array['counts']);

create table outreach_batch_items (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    batch_id uuid not null,
    person_id uuid not null,
    position integer not null,
    -- The contact's primary address when the batch was made; null without one.
    to_email text,
    -- The rendered email, and what the member wrote instead ("Redigera för den här
    -- personen"). Overrides are final text: no variables are filled in again.
    subject text,
    body_text text,
    subject_override text
        constraint outreach_batch_items_subject_override_length
            check (char_length(subject_override) between 1 and 255),
    body_override text
        constraint outreach_batch_items_body_override_length
            check (char_length(body_override) between 1 and 20000),
    -- Variables without a value and without a fallback, per part ("Saknar värde för förnamn").
    missing_subject text[] not null default '{}',
    missing_body text[] not null default '{}',
    excluded boolean not null default false,
    skip_reason text
        constraint outreach_batch_items_skip_reason check (skip_reason in (
            'no_email', 'do_not_contact', 'not_interested', 'suppressed', 'deleted',
            'duplicate_in_batch', 'open_draft_exists', 'missing_variable', 'excluded_by_user',
            'cancelled'
        )),
    status text not null default 'pending'
        constraint outreach_batch_items_status check (status in (
            'pending', 'creating', 'created', 'failed', 'skipped'
        )),
    -- Generated with the item: the idempotency key of the draft (#74), so a retry after a
    -- crash finds the draft it made instead of making a second one.
    email_draft_id uuid not null default gen_random_uuid(),
    error text,
    attempts integer not null default 0
        constraint outreach_batch_items_attempts check (attempts >= 0),
    -- When a throttled item may be tried again (Retry-After, backoff).
    next_attempt_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    -- Soft-deleted with their batch (R4).
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint outreach_batch_items_org_id_key unique (organization_id, id),
    constraint outreach_batch_items_draft_key unique (email_draft_id),
    constraint outreach_batch_items_batch_fkey foreign key (organization_id, batch_id)
        references outreach_batches (organization_id, id),
    constraint outreach_batch_items_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id)
);

create index outreach_batch_items_batch_idx
    on outreach_batch_items (organization_id, batch_id, position);
-- One item per contact; a contact selected twice gets a second row, `duplicate_in_batch`.
create unique index outreach_batch_items_person_key on outreach_batch_items (batch_id, person_id)
    where skip_reason is distinct from 'duplicate_in_batch';
create index outreach_batch_items_person_idx on outreach_batch_items (organization_id, person_id);
create trigger outreach_batch_items_set_updated_at before update on outreach_batch_items
    for each row execute function set_updated_at();
select crm_enable_org_rls('outreach_batch_items');
-- Exclusions, overrides and outcomes are in the history; the job's bookkeeping is not.
select crm_track_history(
    'outreach_batch_items', 'outreach_batch_item',
    array['attempts', 'next_attempt_at', 'missing_subject', 'missing_body', 'position']
);

-- A GDPR erasure (#116) deletes the subject's items (their rendered emails name them).
insert into gdpr_erasable_tables (table_name) values ('outreach_batch_items');

-- The drafts of a batch, for its report and the contact's timeline ("utskick: …").
alter table email_drafts
    add column batch_id uuid,
    add constraint email_drafts_batch_fkey foreign key (organization_id, batch_id)
        references outreach_batches (organization_id, id);
create index email_drafts_batch_idx on email_drafts (organization_id, batch_id)
    where batch_id is not null;

-- The mailbox's "CRM-utskick" folder, found or created once (Graph folder id).
alter table mail_accounts add column outreach_folder_id text;

-- The resume job's work list (ids only): batches queued or running without progress for
-- `p_before` (a worker that died, a queue that was down when "Skapa utkast" was pressed).
create function crm_outreach_stalled_batches(p_before timestamptz)
returns table (organization_id uuid, batch_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select b.organization_id, b.id from public.outreach_batches b
    where b.status in ('queued', 'running') and b.deleted_at is null
      and b.updated_at < p_before
    order by b.updated_at
    limit 100
$$;
revoke all on function crm_outreach_stalled_batches(timestamptz) from public;
grant execute on function crm_outreach_stalled_batches(timestamptz) to crm_app;
create policy outreach_batches_definer on outreach_batches for select to crm_owner
    using (status in ('queued', 'running'));
