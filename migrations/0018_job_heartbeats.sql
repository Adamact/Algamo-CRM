-- Per-job heartbeats (#105): when each scheduled job last started, succeeded or failed.
-- Operational data only (job names, times, an error class name): no personal data and
-- no organization, so it is a global table (src/crm/core/db_tables.py). crm ops-status
-- reads it; the external monitor gets a ping per successful run (HEARTBEAT_URLS).
-- Runs as crm_owner.
create table job_heartbeats (
    job_name text primary key
        constraint job_heartbeats_name check (job_name ~ '^[a-z][a-z0-9_]{1,62}$'),
    last_started_at timestamptz,
    last_succeeded_at timestamptz,
    last_failed_at timestamptz,
    -- The exception class name only, never its message.
    last_error_code text
        constraint job_heartbeats_error_code check (char_length(last_error_code) <= 100),
    expected_interval_minutes int not null
        constraint job_heartbeats_interval check (expected_interval_minutes > 0),
    updated_at timestamptz not null default now()
);

create trigger job_heartbeats_set_updated_at before update on job_heartbeats
    for each row execute function set_updated_at();

-- SELECT, INSERT, UPDATE for the app role (default privileges); never DELETE.
revoke delete on job_heartbeats from crm_app;
