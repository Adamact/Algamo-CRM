-- Precomputed search text for the ⌘K global search (#51).
--
-- Under row-level security Postgres does not use an index for a LIKE (the operator is not
-- leakproof), so a search scans the organization's rows. Folding every row with unaccent
-- at query time made that scan the cost. Each row now carries its folded text, computed
-- on write: a search is a plain LIKE per row.
--
-- `search_vector` is excluded from field history by crm_track_history (0006). The parts are
-- separated by chr(31), with the folded name first (ranking uses it):
--   companies: name, domain, Ort, org.nr
--   people:    name, phone digits, mobile digits
--   deals:     name
-- crm.kunder.search builds its queries on exactly these parts.

alter table companies add column search_vector text generated always as (
    f_unaccent(lower(name)) || chr(31)
    || f_unaccent(lower(coalesce(domain, ''))) || chr(31)
    || f_unaccent(lower(coalesce(city, ''))) || chr(31)
    || coalesce(org_number, '')
) stored;

alter table people add column search_vector text generated always as (
    f_unaccent(lower(coalesce(first_name, '') || ' ' || coalesce(last_name, ''))) || chr(31)
    || regexp_replace(coalesce(phone, ''), '\D', '', 'g') || chr(31)
    || regexp_replace(coalesce(mobile_phone, ''), '\D', '', 'g')
) stored;

alter table deals add column search_vector text generated always as (
    f_unaccent(lower(name))
) stored;
