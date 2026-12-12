-- Offert-PDF:er (#122). Runs as crm_owner.
--
-- A file uploaded to a record, in versions: today the quote's PDF ("Ladda upp PDF"). The
-- table is generic (`target_type`), the UI is quotes only.
--
-- The file itself is not in the database: it lives on the CRM server under CRM_FILES_DIR,
-- encrypted with a key of its own. That key is stored here, encrypted with the shared
-- Fernet keyring (#108) and bound to its row and column, so key rotation re-encrypts only
-- this column (`crm secrets-reencrypt`), and deleting the row (a GDPR erasure, #116) makes
-- the file unreadable at once; a sweep job deletes the file itself.
--
-- Older versions stay ("Version 2", "Version 3 (aktuell)"); "Ta bort" is a soft delete.

create table attachments (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    target_type text not null
        constraint attachments_target_type check (target_type in ('quote')),
    target_id uuid not null,
    -- The original name, NFC, without path separators or control characters.
    file_name text not null
        constraint attachments_file_name_length check (char_length(file_name) between 1 and 255),
    content_type text not null default 'application/pdf'
        constraint attachments_content_type check (content_type in ('application/pdf')),
    size_bytes integer not null
        constraint attachments_size check (size_bytes between 1 and 10485760),
    sha256 char(64) not null
        constraint attachments_sha256 check (sha256 ~ '^[0-9a-f]{64}$'),
    storage_key text not null
        constraint attachments_storage_key_key unique,
    key_enc text not null,
    version integer not null
        constraint attachments_version_positive check (version >= 1),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint attachments_org_id_key unique (organization_id, id),
    -- Two uploads at once get 2 and 3, never two 2s (the quote row is locked as well).
    constraint attachments_version_key unique (organization_id, target_type, target_id, version)
);

create index attachments_target_idx on attachments (organization_id, target_type, target_id);
create trigger attachments_set_updated_at before update on attachments
    for each row execute function set_updated_at();
select crm_enable_org_rls('attachments');
-- Name, size and version are in the field history; the key and the storage path are not.
select crm_track_history('attachments', 'attachment', array['key_enc', 'storage_key']);

-- A GDPR erasure (#116) deletes the PDFs of the subject's quotes for real.
insert into gdpr_erasable_tables (table_name) values ('attachments');

-- "Förbered e-post med offert": which PDF version the draft carried, for the quote's
-- Historik ("… (version 2)").
alter table email_drafts
    add column attachment_id uuid,
    add constraint email_drafts_attachment_fkey foreign key (organization_id, attachment_id)
        references attachments (organization_id, id) on delete set null (attachment_id);
