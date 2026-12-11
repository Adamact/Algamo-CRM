-- Idempotency keys of the public API's write endpoints (#136). Runs as crm_owner.
--
-- A POST to /api/v1 with an `Idempotency-Key` header stores the key, a hash of the
-- request and the response here, in the same transaction as the write it describes: a
-- repeat within 24 hours gets the stored response and changes nothing; the same key with
-- another request gets 422. A write that fails rolls its key back, so a retry runs again.
-- Rows are purged after 24 hours by the `api_housekeeping` job (crm.public_api.idempotency).
--
-- NOTE: 0064 may also be taken by other open PRs; whichever merges later renumbers.

create table api_idempotency_keys (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    api_key_id uuid not null,
    idempotency_key text not null
        constraint api_idempotency_keys_key_format
            check (idempotency_key ~ '^[\x21-\x7E]{1,255}$'),
    -- SHA-256 of the method, the route and the canonical JSON body: never the body itself.
    request_hash bytea not null
        constraint api_idempotency_keys_request_hash_length check (octet_length(request_hash) = 32),
    -- Null while the write is in its transaction (no other transaction sees the row then).
    response_status int,
    -- The response body as the client got it: the record, as the read API shows it.
    response_body jsonb,
    created_at timestamptz not null default now(),
    -- A key of another organization can never be named.
    constraint api_idempotency_keys_api_key_fk
        foreign key (organization_id, api_key_id) references api_keys (organization_id, id),
    constraint api_idempotency_keys_key_unique
        unique (organization_id, api_key_id, idempotency_key)
);

create index api_idempotency_keys_organization_id_created_at_idx
    on api_idempotency_keys (organization_id, created_at);

select crm_enable_org_rls('api_idempotency_keys');

-- The purge removes rows older than 24 hours (and a write reuses an expired key's slot).
grant delete on api_idempotency_keys to crm_app;

-- The purge asks which organizations have expired keys: organization ids only, nothing
-- else crosses organizations. It then works in one system_tx per organization.
create policy api_idempotency_keys_definer_read on api_idempotency_keys for select
    to crm_owner using (true);

create function crm_api_idempotency_purge_orgs(p_before timestamptz)
returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct k.organization_id
    from public.api_idempotency_keys k
    where k.created_at < p_before
$$;

revoke execute on function crm_api_idempotency_purge_orgs(timestamptz) from public;
grant execute on function crm_api_idempotency_purge_orgs(timestamptz) to crm_app;
