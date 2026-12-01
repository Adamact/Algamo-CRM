-- GDPR provenance and objection per contact (#111). Runs as crm_owner.
--
-- Legal basis, data source and "Kontakta inte" live on the contact (people) and are
-- tracked by its history trigger like every other column. The organization's privacy
-- settings (default legal basis, the balancing test, the privacy notice link and the
-- retention period) are the typed settings section `privacy` in organizations.settings
-- (crm.privacy.settings), which gives them RLS, field history and audit already.

alter table people
    add column legal_basis text not null default 'legitimate_interest'
        constraint people_legal_basis check (legal_basis in (
            'legitimate_interest', 'contract', 'consent', 'legal_obligation', 'other'
        )),
    add column legal_basis_note text
        constraint people_legal_basis_note_length check (length(legal_basis_note) <= 2000),
    add column data_source text not null default 'manual'
        constraint people_data_source check (data_source in (
            'manual', 'import', 'email', 'web_form', 'referral', 'event', 'other'
        )),
    add column data_source_detail text
        constraint people_data_source_detail_length check (length(data_source_detail) <= 500),
    add column collected_at timestamptz,
    add column privacy_info_provided_at timestamptz,
    add column do_not_contact boolean not null default false,
    add column objected_at timestamptz,
    add column objection_note text
        constraint people_objection_note_length check (length(objection_note) <= 2000);

-- Existing contacts were collected when they were created. A backfill, not a change: no
-- history rows (triggers off) and the owner must see every organization (FORCE off).
alter table people no force row level security;
alter table people disable trigger user;
update people set collected_at = created_at;
alter table people enable trigger user;
alter table people force row level security;

alter table people
    alter column collected_at set default now(),
    alter column collected_at set not null;

-- "Kontakta inte" and "Ej informerad" filters on the contacts table.
create index people_organization_do_not_contact_idx on people (organization_id)
    where do_not_contact and deleted_at is null;
