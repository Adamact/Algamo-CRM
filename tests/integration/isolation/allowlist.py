"""Exemptions from the schema contract, each with the reason it is safe.

Tables without `organization_id` at all belong in `GLOBAL_TABLES`
(src/crm/core/db_tables.py), not here. This file is for org-scoped tables that
legitimately skip one check. `test_every_allowlist_entry_is_justified` requires a reason.
"""

ALLOWLIST: dict[tuple[str, str], str] = {
    # Inkommande formulär (#123): the delivery log of a website form.
    ("inbound_submissions", "deleted_at"): (
        "a delivery log that is never deleted: the 90-day purge and a GDPR erasure null its "
        "payload instead (crm.inbound.retention)"
    ),
    ("inbound_submissions", "history_trigger"): (
        "its status is processing bookkeeping; the records it creates carry their own "
        "history (actor Webbformulär), and purges and retries are audited"
    ),
    # Utgående webhooks (#137): the delivery log of an endpoint.
    ("webhook_deliveries", "deleted_at"): (
        "a delivery log that is never deleted: the 30-day purge and a GDPR erasure null its "
        "payload instead (crm.webhooks.retention); a trigger blocks a hard delete"
    ),
    ("webhook_deliveries", "history_trigger"): (
        "its status is delivery bookkeeping; the endpoint's own changes are in its history, "
        "and retries, auto-disable and purges are audited"
    ),
    # The Claude connector (#391): a member's connection is revoked, never soft-deleted.
    ("mcp_grants", "deleted_at"): (
        "a connection ends by revocation (revoked_at, revoke_reason, in its history and the "
        "audit log) and stays listed for the audit trail; it is never soft-deleted"
    ),
    # Its codes and tokens: SHA-256 hashes with an expiry, deleted when the grant is revoked
    # and by the cleanup job a day after they expire.
    ("mcp_tokens", "deleted_at"): (
        "hashes of short-lived credentials, not business data: a revoked or expired token "
        "must stop existing, so it is deleted, never kept as a soft-deleted row"
    ),
    ("mcp_tokens", "history_trigger"): (
        "issuing and rotating tokens is bookkeeping; the grant they belong to carries the "
        "history (approval, revocation) and every tool call is audited"
    ),
    ("mcp_tokens", "hard_delete_trigger"): (
        "revocation and the cleanup job delete tokens (crm.mcp.storage.revoke_grants, "
        "crm_purge_mcp); keeping a revoked credential would serve no audit purpose"
    ),
    ("mcp_tokens", "no_delete"): (
        "crm_app deletes a revoked grant's tokens in the same transaction as the revocation, "
        "under row-level security in the grant's organization"
    ),
    # Support access (#33): grants are revoked or expire, never deleted; the history
    # trigger blocks a hard delete.
    ("support_access_grants", "deleted_at"): (
        "a grant ends by revocation or expiry, both kept for the audit trail; it is never deleted"
    ),
    # Duplicate detection (#42): a derived lookup of companies.name, kept by a trigger,
    # that crm_app may only read (searched through crm_company_name_candidates()).
    ("company_name_keys", "deleted_at"): (
        "derived from companies.name by a trigger; the company row carries the soft delete"
    ),
    ("company_name_keys", "history_trigger"): (
        "derived index data; the history of the name is on the company itself"
    ),
    ("company_name_keys", "hard_delete_trigger"): (
        "removed only when its company is hard-deleted (GDPR erasure), by the trigger"
    ),
    # The Dubbletter page (#63): the contacts' twin of company_name_keys.
    ("person_name_keys", "deleted_at"): (
        "derived from people's names by a trigger; the person row carries the soft delete"
    ),
    ("person_name_keys", "history_trigger"): (
        "derived index data; the history of the name is on the person itself"
    ),
    ("person_name_keys", "hard_delete_trigger"): (
        "removed only when its person is hard-deleted (GDPR erasure), by the trigger"
    ),
    ("duplicate_dismissals", "deleted_at"): (
        '"Ångra" sets revoked_at instead: a dismissal is never deleted, and revoking it '
        "is itself history (#63)"
    ),
    ("memberships", "deleted_at"): (
        "leaving an organization is a deactivation (status, deactivated_at), not a soft "
        "delete; memberships are never hard-deleted by the app"
    ),
    ("record_events", "deleted_at"): "append-only history (R4): rows are never deleted",
    ("record_events", "history_trigger"): "it is the history itself",
    ("record_events", "hard_delete_trigger"): (
        "append-only: crm_block_history_mutation rejects UPDATE and DELETE instead"
    ),
    ("audit_log", "deleted_at"): "append-only audit log (R4): rows are never deleted",
    ("audit_log", "history_trigger"): "the audit log is itself the record of changes",
    ("audit_log", "hard_delete_trigger"): (
        "append-only: its own trigger rejects UPDATE and DELETE (redaction excepted, #19)"
    ),
    ("org_calendar_settings", "deleted_at"): (
        "one settings row per organization (#86), changed in place and never deleted"
    ),
    ("org_follow_up_settings", "deleted_at"): (
        "one settings row per organization (#86), changed in place and never deleted"
    ),
    ("org_dashboard_settings", "deleted_at"): (
        "one settings row per organization (#98), changed in place and never deleted"
    ),
    ("deal_stage_transitions", "deleted_at"): (
        "append-only log of the stages deals entered (#98): the app role may only insert and "
        "read, so rows are never deleted"
    ),
    ("deal_stage_transitions", "history_trigger"): (
        "it is itself a history: written by a trigger on deals, whose stage changes are in "
        "the deal's field history"
    ),
    ("outreach_events", "deleted_at"): (
        "append-only log of outreach (#81, #87): never deleted; a manual entry is undone by "
        "voiding it (voided_at), and a GDPR erasure removes the contact's events"
    ),
    ("merge_operations", "deleted_at"): (
        "append-only record of merges (#62): never deleted; an undo sets undone_at and a "
        "GDPR erasure only scrubs the snapshots"
    ),
    ("audit_log", "organization_id"): (
        "platform-level rows (e.g. organization creation by the platform admin) have no "
        "organization; RLS still limits crm_app to the current organization's rows"
    ),
    # GDPR erasure (#116): the two records that an erasure happened. Append-only for
    # crm_app (no UPDATE, no DELETE); the log is written by crm_gdpr_begin_erasure.
    ("gdpr_erasure_log", "deleted_at"): "append-only record of erasures: never deleted",
    ("gdpr_erasure_log", "history_trigger"): (
        "it is itself the record of the erasure; a history row would only repeat it"
    ),
    ("gdpr_erasure_log", "hard_delete_trigger"): (
        "crm_app has no DELETE and no UPDATE on it; only offboarding (#118) and an admin's "
        "audited crm_remove_gdpr_suppression (#112) remove a row"
    ),
    ("gdpr_suppressions", "deleted_at"): (
        "a suppression is never soft-deleted; an admin lifts one with a reason through "
        "crm_remove_gdpr_suppression, audited as gdpr.suppression_removed (#112)"
    ),
    ("gdpr_suppressions", "history_trigger"): (
        "keyed hashes only; the erasure log and the audit entry record who and when"
    ),
    ("gdpr_suppressions", "hard_delete_trigger"): (
        "crm_app has no DELETE and no UPDATE on it; only offboarding (#118) and an admin's "
        "audited crm_remove_gdpr_suppression (#112) remove a row"
    ),
    # Newsletter consent (#138): a consent ends (withdrawn, expired) and is never deleted
    # by the app; a GDPR erasure removes the subject's rows.
    ("marketing_consents", "deleted_at"): (
        "a consent is ended by its status (withdrawn, expired), never deleted; only the GDPR "
        "erasure removes rows"
    ),
    # The marketing suppression list: append-only, keyed hashes, survives every erasure.
    ("marketing_suppressions", "deleted_at"): (
        "a suppression is permanent: removing it would let someone who said no be mailed "
        "again; a new double opt-in lifts it (lifted_at) and the row stays"
    ),
    ("marketing_suppressions", "history_trigger"): (
        "append-only keyed hashes; created_at, created_by_user_id, lifted_at and the audit "
        "entry record who and when"
    ),
    # Import staging (#54): transient working data, documented in crm.imports. The
    # business records a commit creates get field history and soft delete (#60).
    ("notification_daily_runs", "deleted_at"): (
        "job bookkeeping (#96): one marker per organization and day, never deleted"
    ),
    ("notification_daily_runs", "history_trigger"): (
        "job bookkeeping (#96): it only records that the day's notifications were made"
    ),
    ("import_batches", "deleted_at"): (
        "a batch is never deleted at all (crm_block_hard_delete); cancel and expiry are statuses"
    ),
    ("import_batches", "history_trigger"): (
        "staging metadata, not business data; every change is in the audit log"
    ),
    ("import_sources", "deleted_at"): "staging working data: removed explicitly, audited",
    ("import_sources", "history_trigger"): "staging working data, not business data",
    ("import_sources", "hard_delete_trigger"): (
        "removing a source of a draft batch deletes it and its rows (#54)"
    ),
    ("import_sources", "no_delete"): "removing a source of a draft batch deletes it (#54)",
    ("import_rows", "deleted_at"): (
        "staged rows are transient personal data: deleted on re-stage, cancel and expiry"
    ),
    ("import_rows", "history_trigger"): (
        "staged values are not business data; committed records get history in #60"
    ),
    ("import_rows", "hard_delete_trigger"): (
        "re-staging, cancel and the retention job delete staged rows (data minimisation)"
    ),
    ("import_rows", "no_delete"): (
        "re-staging, cancel and the retention job delete staged rows (data minimisation)"
    ),
    # Quote numbers (#119): a per-year counter, not a record.
    ("quote_number_sequences", "deleted_at"): (
        "a counter row per organization and year; never deleted (crm_block_hard_delete)"
    ),
    ("quote_number_sequences", "history_trigger"): (
        "each allocated number is in its quote's created event; the counter has no history"
    ),
    # Public API idempotency keys (#136): a 24-hour replay cache of write responses.
    ("api_idempotency_keys", "deleted_at"): (
        "a replay cache, not a record: purged after 24 hours by api_housekeeping"
    ),
    ("api_idempotency_keys", "history_trigger"): (
        "the write it caches has its own field history and audit row; the cache has none"
    ),
    ("api_idempotency_keys", "hard_delete_trigger"): (
        "expired keys (24 hours) are deleted by the purge job and when a key is reused"
    ),
    ("api_idempotency_keys", "no_delete"): (
        "expired keys (24 hours) are deleted by the purge job and when a key is reused"
    ),
    # Newsletter ESP sync (#141): what the CRM put in the organization's ESP, for diffing.
    ("esp_contact_links", "deleted_at"): (
        "sync bookkeeping, not a record: a link goes when its address is on no ESP list"
    ),
    ("esp_contact_links", "history_trigger"): (
        "the consent, suppression and erasure that move a contact have their own history"
    ),
    ("esp_contact_links", "hard_delete_trigger"): (
        "the sync deletes a link once the ESP contact is off every list or deleted (erasure)"
    ),
    ("esp_contact_links", "no_delete"): (
        "the sync deletes a link once the ESP contact is off every list or deleted (erasure)"
    ),
    # ESP webhook events (#142): an idempotency log of what the ESP posted, hashes only.
    ("esp_webhook_events", "deleted_at"): (
        "an idempotency log, not a record: purged 180 days after processing"
    ),
    ("esp_webhook_events", "history_trigger"): (
        "the consent and suppression an event changes have their own history and audit row"
    ),
    ("esp_webhook_events", "hard_delete_trigger"): (
        "the nightly job deletes events 180 days after processing (audited per run)"
    ),
    ("esp_webhook_events", "no_delete"): (
        "the nightly job deletes events 180 days after processing (audited per run)"
    ),
    # Website newsletter signups (#143): the delivery log of a signup endpoint.
    ("newsletter_signups", "deleted_at"): (
        "a delivery log that is never deleted (a trigger blocks it): a GDPR erasure clears "
        "its contact, hash and payload instead (erase_signup_data)"
    ),
    ("newsletter_signups", "history_trigger"): (
        "its status is processing bookkeeping; the contact and consent a signup creates "
        "carry their own history (Anmälan till nyhetsbrevet), and the purge is audited"
    ),
}
