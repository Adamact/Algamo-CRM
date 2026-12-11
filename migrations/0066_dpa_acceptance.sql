-- DPA acceptance and user notices (#114). Runs as crm_owner.
--
-- 1. organizations.gdpr_role: Älgamo is the controller for its own organization
--    (`controller_self`, set by the operator with `crm org-set-gdpr-role`) and the
--    processor for every other one (`customer_controller`, which must accept the DPA).
--    organizations is history-tracked since 0006, so a role change is in its timeline.
--    The acceptance itself (version, who, when, stated role) is server-set keys of the
--    typed settings section `privacy` (crm.privacy.settings), so it is in the history
--    as `settings.privacy` like the rest of the privacy settings.
alter table organizations
    add column gdpr_role text not null default 'customer_controller'
        constraint organizations_gdpr_role check (
            gdpr_role in ('controller_self', 'customer_controller')
        );

-- 2. user_notice_dismissals: which platform notices (the sub-processor change banner)
--    a user has dismissed. Platform-level and user-scoped like mail_accounts: no
--    organization_id (listed in GLOBAL_TABLES), and the app role sees only the current
--    user's rows. A notice key names the notice and its version, so a new change shows a
--    new banner. Never business data.
create table user_notice_dismissals (
    user_id uuid not null references users (id),
    notice_key text not null
        constraint user_notice_dismissals_key check (notice_key ~ '^[a-z0-9][a-z0-9._:-]{0,99}$'),
    dismissed_at timestamptz not null default now(),
    primary key (user_id, notice_key)
);

alter table user_notice_dismissals enable row level security;
alter table user_notice_dismissals force row level security;
create policy user_notice_dismissals_owner on user_notice_dismissals for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());

-- A dismissal is permanent for its key: no updates (and, by the default privileges, no
-- deletes) for the app role.
revoke update on user_notice_dismissals from crm_app;
