-- Trigram indexes for the record table's search (#38). Runs as crm_owner.
-- companies (0016) and people (0019) already have their name indexes; these add deals
-- and e-mail addresses. The expressions match crm.records.query exactly.

create index deals_name_search_idx on deals using gin (f_unaccent(lower(name)) gin_trgm_ops);
create index person_emails_email_search_idx on person_emails using gin (email gin_trgm_ops);
create index companies_domain_search_idx
    on companies using gin (f_unaccent(lower(coalesce(domain, ''))) gin_trgm_ops);
