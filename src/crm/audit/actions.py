"""The audit action catalog: every action `audit_log.action` may hold, with the model its
`metadata` must satisfy.

Metadata never contains secrets, tokens, links, passwords or email bodies: every model
rejects keys named `token`, `link`, `password` or `body` (at any depth). Other epics add
their actions here, with a Swedish label `audit.actions.<action>` in the frontend catalog
(tests/unit/test_audit_actions.py checks both).
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

FORBIDDEN_KEYS = frozenset({"token", "link", "password", "body"})


class UnknownAuditAction(ValueError):
    """The action is not in the catalog."""


def _forbidden_keys(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in FORBIDDEN_KEYS:
                found.add(str(key))
            found |= _forbidden_keys(child)
    elif isinstance(value, list | tuple):
        for child in value:
            found |= _forbidden_keys(child)
    return found


class AuditMetadata(BaseModel):
    """Base model: extra keys are allowed (epics document theirs), forbidden ones never."""

    model_config = ConfigDict(extra="allow", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _no_secrets(cls, data: Any) -> Any:
        found = _forbidden_keys(data)
        if found:
            raise ValueError(f"metadata must not contain {sorted(found)}")
        return data

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        declared = {name.lower() for name in getattr(cls, "__annotations__", {})}
        if declared & FORBIDDEN_KEYS:
            raise TypeError(f"{cls.__name__} declares a forbidden metadata field")


class HttpRequestMetadata(AuditMetadata):
    # Path parameters named *_id with UUID values; never other path parts.
    path_ids: dict[str, str] = {}
    # Extra keys: `actor` (a sessionless caller, #84) and `api_key` (a public API request,
    # #136: the key's id, prefix, name and creator, never the key or its hash).


class RoleChangeMetadata(AuditMetadata):
    from_role: str
    to_role: str


class ReasonMetadata(AuditMetadata):
    reason: str


class RedactionMetadata(ReasonMetadata):
    record_events: int
    audit_rows: int


class ErasureMetadata(ReasonMetadata):
    table: str


class HandoverMetadata(AuditMetadata):
    # Överlämning (#31): ids and counts per entity type; the note is the giver's own text.
    to_user_id: str
    record_count: int
    from_user_id: str | None = None
    counts: dict[str, int] = {}
    skipped: int = 0
    note: str | None = None


class SessionRevocationMetadata(AuditMetadata):
    # The user whose sessions ended and how many (#107); never names or addresses.
    user_id: str
    count: int


class UserAccountMetadata(AuditMetadata):
    # The platform admin's user page: the account acted on, by id only.
    user_id: str


class UserPreferencesMetadata(AuditMetadata):
    # Inställningar → Utseende: each changed preference as {"from": key, "to": key}, e.g.
    # {"ui_font": {"from": "system", "to": "serif"}}. Option keys only, never free text.
    changed: dict[str, dict[str, str]]


class LocaleChangedMetadata(AuditMetadata):
    # Inställningar → Profil → Språk (#134): the user's choice before and after; None is
    # "the organization's default language".
    from_locale: Literal["sv", "en"] | None
    to_locale: Literal["sv", "en"] | None


class LoginThrottleMetadata(AuditMetadata):
    # "account" or "ip"; the keyed hash of the email, never the email itself (#107).
    kind: str
    email_hmac: str | None = None
    ip_prefix: str | None = None
    minutes: int


class RestoreMetadata(AuditMetadata):
    # A restore from backup (#110): the time the data was rewound to (ISO 8601, UTC) and
    # who ran it (the operator's own name or login, as they typed it).
    restore_point: str
    operator: str


class ReencryptMetadata(AuditMetadata):
    # Counts per "<table>.<column>"; never values (#108).
    dry_run: bool
    columns: dict[str, dict[str, int]]


class ExportRateLimitMetadata(AuditMetadata):
    # The user, the bucket and how many refusals this hour (#109); no PII.
    user_id: str
    bucket: str
    hits: int


class MailAccountMetadata(AuditMetadata):
    # The connected mailbox (#69): its address and provider, never a token.
    email_address: str
    provider: str


class MailLifecycleMetadata(MailAccountMetadata):
    # Unlinked or disconnected (#70): why (`user`, `member_removed`, `member_left`) and how
    # many synced messages were removed with it (#77; 0 until messages exist).
    reason: str
    messages_removed: int = 0


class MailConnectRefusedMetadata(AuditMetadata):
    # "Anslut Gmail" refused (#125): Google granted a scope outside the policy (R1, ADR
    # 0004). The grant was revoked and nothing was stored, the address included.
    provider: str
    reason: str


class CalendarMetadata(AuditMetadata):
    # "Anslut kalender" (#127): the provider; on disconnect, whether the member kept the
    # synced meetings and how many were removed; on a share change, the new level.
    provider: str | None = None
    keep_meetings: bool | None = None
    removed: int | None = None
    share: Literal["subject", "time_only"] | None = None


class TenantConsentMetadata(AuditMetadata):
    # An admin consent request or approval (#71): the tenant, never a person. `actor`
    # is `system:admin-consent` when Microsoft's redirect recorded it (no session).
    provider: str
    provider_tenant_id: str | None = None
    tenant_domain: str | None = None
    actor: str | None = None


class EmailExclusionMetadata(AuditMetadata):
    # An address or @domain that is never synced (#78), and whose list it was on.
    pattern: str
    scope: str


class EmailPurgeMetadata(EmailExclusionMetadata):
    # How many stored messages the exclusion's purge removed; never their content.
    count: int


class ImportBatchMetadata(AuditMetadata):
    # An import batch (#54): ids and counts only, never a cell value.
    batch_id: str


class ImportMappingMetadata(AuditMetadata):
    # Saved column mappings (#66): created, deleted and restored name the template.
    template_id: str
    name: str | None = None


class ImportMappingRenameMetadata(AuditMetadata):
    template_id: str
    old: str
    new: str


class ImportSourceMetadata(ImportBatchMetadata):
    source_id: str
    shape: str


class ImportPersonalIdMetadata(ImportBatchMetadata):
    # The column a member confirmed holds no personnummer worth guarding (#54, #57).
    source_id: str
    column_key: str


class ImportPurgeMetadata(ImportBatchMetadata):
    # What the retention job (or a cancel) removed: a reason and a row count.
    reason: str
    rows: int


class ImportStartedMetadata(ImportBatchMetadata):
    # "Starta import" (#60): how many rows the job will import.
    rows: int


class ImportCommittedMetadata(ImportBatchMetadata):
    # The finished import (#60): counts per entity and action, never a value.
    committed: dict[str, dict[str, int]]
    failed: int
    skipped: int
    # Rows left out in Granska; absent from imports committed before it was counted.
    excluded: int = 0
    not_imported: int
    # Contact rows skipped for an erased person's address (#112); absent before it.
    suppressed: int = 0


class ImportFailedMetadata(ImportBatchMetadata):
    # The import stopped (#60), e.g. `importer_not_member`.
    code: str


class ImportUndoneMetadata(ImportBatchMetadata):
    # "Ångra import" (#61): what went to the Papperskorg or back, and what was kept.
    deleted: dict[str, int]
    reverted: dict[str, int]
    kept: int
    fields_kept: int


class DuplicateMetadata(AuditMetadata):
    # "Skapa ändå" (#42): the duplicate candidates the creator saw; ids only.
    entity_type: str
    candidate_ids: list[str]


class BulkMetadata(AuditMetadata):
    # A bulk action (#44): what was done to which records; ids and option values only.
    entity_type: str
    action: str
    count: int
    skipped: int = 0
    params: dict[str, object] = {}
    ids: list[str] = []


class GdprExportMetadata(AuditMetadata):
    # A register extract (#115): who the subject is as an id or an e-mail HMAC, and how
    # many rows per category; never the content.
    subject_type: str
    subject_id: str | None = None
    email_hmac: str | None = None
    counts: dict[str, int] = {}


class RetentionKeptMetadata(AuditMetadata):
    # "Behåll" in the retention review (#117): until when; the reason is in the
    # contact's own history, not here.
    keep_until: str


class DncOverrideMetadata(AuditMetadata):
    # "Skapa utkast ändå" for a contact marked "Kontakta inte" (#112): which draft. The
    # reason is on the draft, shown in the contact's timeline, not here.
    draft_id: str


class SuppressionRemovedMetadata(AuditMetadata):
    # An admin lifted a GDPR suppression (#112): the keyed hash, never the address, and
    # why ("Personen har själv bett om att bli kund").
    email_hash: str
    reason: str


class GdprErasureMetadata(AuditMetadata):
    # A permanent erasure (#116): its id in gdpr_erasure_log, why, and how many rows per
    # category. Never a name or an address.
    erasure_id: str
    reason: str
    counts: dict[str, int] = {}


class EmailDraftMetadata(AuditMetadata):
    # A prepared email (#74): for whom, from which template and how it was opened.
    # Never the subject, the text or an address.
    contact_id: str
    open_method: str
    template_id: str | None = None


class IdentityLinkedMetadata(AuditMetadata):
    # An external sign-in account was linked to a user (#7, #124), at platform level: the
    # user's id and the provider (`microsoft`, `google`), never the address or the subject.
    user_id: str
    provider: str


class OpenMethodChangedMetadata(AuditMetadata):
    # **Öppna utkast i** (#75, #124): the member's own choice in this organization.
    from_method: str
    to_method: str


class DraftSentMetadata(AuditMetadata):
    # A member marked a prepared email as sent by hand (#81): for whom and when.
    contact_id: str
    sent_at: str


class OutreachVoidMetadata(AuditMetadata):
    # "Ångra" on an outreach event (#81): whose outreach; the reason is the member's text.
    contact_id: str
    reason: str | None = None


class DuplicateDismissalMetadata(AuditMetadata):
    """ "Inte dubbletter" and its "Ångra" (#63): which pair."""

    entity_type: str
    record_a_id: str
    record_b_id: str


class NewsletterMetadata(AuditMetadata):
    # Newsletter consent and the marketing suppression list (#138): ids, reasons and
    # counts only. Never an address, a hash, an IP address or the consent text.
    person_id: str | None = None
    consent_id: str | None = None
    suppression_id: str | None = None
    reason: str | None = None
    count: int | None = None


class NewsletterSignupMetadata(AuditMetadata):
    # Website newsletter signups (#143): the endpoint, changed field names, the rotated
    # secret's grace period, and the purge's erasure id. Never a secret, an address or
    # the consent text.
    endpoint_id: str | None = None
    fields: list[str] = []
    previous_valid_until: str | None = None
    erasure_id: str | None = None


class EspMetadata(AuditMetadata):
    # The newsletter ESP connection (#141): provider, field names, counts and short error
    # codes only. Never the API key, its hint, an address or a provider message.
    provider: str | None = None
    fields: list[str] = []
    key_changed: bool | None = None
    pending_erasures: int | None = None
    ok: bool | None = None
    code: str | None = None
    segment_id: str | None = None


class EspEventMetadata(AuditMetadata):
    # ESP webhooks and the reconciliation (#142): event types, counts and codes only.
    # Never an address, a hash or the webhook token.
    event_type: str | None = None
    checked: int | None = None
    applied: int | None = None
    already: int | None = None
    count: int | None = None
    code: str | None = None


class EspSyncMetadata(AuditMetadata):
    # One sync's counts (#141).
    audience: int = 0
    segments: int = 0
    upserted: int = 0
    added_to_segments: int = 0
    removed: int = 0
    deleted: int = 0
    skipped_suppressed: int = 0


class ApiKeyMetadata(AuditMetadata):
    # An API key (#135): its prefix (shown in the UI) and, on creation, its scopes and
    # expiry. Never the key or its hash.
    key_prefix: str
    scopes: list[str] = []
    expires_at: str | None = None


class McpGrantMetadata(AuditMetadata):
    # A connection of the Claude connector (#391): the client's name and, on creation, the
    # scopes; on revocation the reason (member, admin, connector_disabled, client,
    # token_reuse, expired). Never a code or token.
    client_name: str | None = None
    scopes: list[str] = []
    reason: str | None = None


class McpConnectorMetadata(AuditMetadata):
    # The Claude connector switched off: how many connections that revoked. Changes through
    # it allowed or stopped (`mcp.write_enabled`, `mcp.write_disabled`): nothing more.
    revoked_grants: int = 0


class McpToolMetadata(AuditMetadata):
    # A tool call through the Claude connector: the tool's name only, never its arguments
    # (a search text can name a person). A write tool's changes are in the record's field
    # history (source `mcp`, the member as actor).
    tool: str


class ExportMetadata(AuditMetadata):
    row_count: int | None = None
    format: str | None = None
    # The view export (#64): which list, and whether only the selected rows.
    entity_type: str | None = None
    selected_only: bool | None = None


class BackupMetadata(AuditMetadata):
    """The organization backup (#64): rows per file when the export started."""

    row_counts: dict[str, int]


class GdprRoleMetadata(AuditMetadata):
    """The operator's `crm org-set-gdpr-role` (#114)."""

    old: str
    new: str
    operator: str


class DpaAcceptedMetadata(AuditMetadata):
    """An org admin accepted the DPA (#114); the actor is the row's user."""

    version: str
    previous_version: str | None = None


class OffboardingMetadata(AuditMetadata):
    """Offboarding an organization (#118)."""

    scheduled_at: str | None = None
    export_at: str | None = None
    waiver: str | None = None
    memberships_ended: int | None = None
    invitations_revoked: int | None = None
    memberships_restored: int | None = None


class OrgPurgedMetadata(AuditMetadata):
    """A platform row after an organization is deleted (#118): its old id and a count."""

    purged_org_id: str
    rows: int


class InboundEndpointMetadata(AuditMetadata):
    # Inkommande formulär (#123): ids only, never a secret.
    endpoint_id: str


class InboundEndpointUpdateMetadata(InboundEndpointMetadata):
    fields: list[str]


class InboundSecretRotatedMetadata(InboundEndpointMetadata):
    # Until when the previous secret still verifies (ISO 8601).
    previous_valid_until: str


class InboundRetryMetadata(InboundEndpointMetadata):
    submission_id: str


class InboundPurgeMetadata(AuditMetadata):
    submissions: int
    retention_days: int


class WebhookMetadata(AuditMetadata):
    # Utgående webhooks (#137): ids only, never a URL or a secret.
    endpoint_id: str


class WebhookCreatedMetadata(WebhookMetadata):
    # The admin confirmed that data leaves the CRM for a recipient the organization
    # answers for (GDPR).
    gdpr_confirmed: bool


class WebhookUpdateMetadata(WebhookMetadata):
    fields: list[str]


class WebhookRetryMetadata(WebhookMetadata):
    delivery_id: str


class WebhookAutoDisabledMetadata(WebhookMetadata):
    consecutive_failures: int


class WebhookPurgeMetadata(AuditMetadata):
    deliveries: int
    retention_days: int


class FortnoxMetadata(AuditMetadata):
    # Fortnox (#129): ids and codes only, never a token or the provider's message.
    connection_id: str | None = None


class FortnoxConnectedMetadata(FortnoxMetadata):
    scopes: list[str]


class FortnoxDisconnectedMetadata(FortnoxMetadata):
    # Whether Fortnox confirmed revoking the refresh token (best effort).
    revoked: bool


class FortnoxRefreshFailedMetadata(FortnoxMetadata):
    reason: str


class SupportGrantMetadata(AuditMetadata):
    """Support access (#33). The free-text reason stays on the grant, not in the log."""

    granted_to_user_id: str | None = None
    level: str | None = None
    hours: int | None = None
    expires_at: str | None = None


CATALOG: dict[str, type[AuditMetadata]] = {
    "http.request": HttpRequestMetadata,
    "auth.signed_in": AuditMetadata,
    "auth.signed_out": AuditMetadata,
    "auth.sign_in_failed": AuditMetadata,
    # Google sign-in (#124) writes signed_in {method} and sign_in_failed {method, reason}
    # at platform level; linking an account is identity_linked.
    "auth.identity_linked": IdentityLinkedMetadata,
    "auth.password_reset_link_created": AuditMetadata,
    "auth.password_reset_completed": AuditMetadata,
    "auth.session_revoked": SessionRevocationMetadata,
    "auth.sessions_revoked_others": SessionRevocationMetadata,
    "auth.sessions_revoked_by_operator": SessionRevocationMetadata,
    "auth.login_throttled": LoginThrottleMetadata,
    "user.preferences_updated": UserPreferencesMetadata,
    "auth.locale_changed": LocaleChangedMetadata,
    "member.invited": AuditMetadata,
    "member.joined": AuditMetadata,
    "member.role_changed": RoleChangeMetadata,
    "member.deactivated": AuditMetadata,
    "member.reactivated": AuditMetadata,
    "member.left": AuditMetadata,
    "member.handover": HandoverMetadata,
    "member.password_reset_link_created": AuditMetadata,
    "invite.rotated": AuditMetadata,
    "invite.revoked": AuditMetadata,
    "org.created": AuditMetadata,
    "admin.user_deactivated": UserAccountMetadata,
    "admin.user_reactivated": UserAccountMetadata,
    "org.settings_updated": AuditMetadata,
    "follow_up.recomputed": AuditMetadata,
    # Actions on a follow-up (#91): ids and option values only, never a note or a reason.
    "follow_up.created": AuditMetadata,
    "follow_up.snoozed": AuditMetadata,
    "follow_up.skipped": AuditMetadata,
    "follow_up.completed": AuditMetadata,
    "follow_up.marked_replied": AuditMetadata,
    "follow_up.reassigned": AuditMetadata,
    "follow_up.sequence_closed": AuditMetadata,
    "follow_up.sequence_continued": AuditMetadata,
    "follow_up.cancelled": AuditMetadata,
    "follow_up.undone": AuditMetadata,
    # Bulk actions of the queue page (#90): one entry per batch, metadata {batch_id,
    # requested, applied, skipped, skipped_reasons, params} (ids and option values only).
    "follow_up.bulk_snooze": AuditMetadata,
    "follow_up.bulk_complete": AuditMetadata,
    "follow_up.bulk_reassign": AuditMetadata,
    "org.slug_changed": AuditMetadata,
    # The one-off quote backfill (#119): metadata {created, skipped} (counts only).
    "quotes.backfilled": AuditMetadata,
    # The offert status workflow (#121): metadata {action, from, to, deal_moved?} (the
    # expiry job writes action `expire` as the system); "Ny version" {new_quote_id,
    # status}; "Förbered e-post" {draft_id, open_method}. Never the reason's text.
    "quote.status_changed": AuditMetadata,
    "quote.new_version": AuditMetadata,
    "quote.draft_prepared": AuditMetadata,
    # The quote's PDF (#122): metadata {attachment_id, version, size_bytes?}; never the
    # file name or the content.
    "attachment.uploaded": AuditMetadata,
    "attachment.deleted": AuditMetadata,
    "attachment.restored": AuditMetadata,
    # Utskick (#144): metadata {batch_id, counts (recipients, skipped, drafts, created,
    # failed), source}; an item's change {batch_id, excluded, subject_overridden,
    # body_overridden}. Never names, addresses or the text.
    "outreach_batch.created": AuditMetadata,
    "outreach_batch.item_updated": AuditMetadata,
    "outreach_batch.started": AuditMetadata,
    "outreach_batch.cancelled": AuditMetadata,
    "outreach_batch.retried": AuditMetadata,
    "outreach_batch.completed": AuditMetadata,
    "outreach_batch.deleted": AuditMetadata,
    "records.exported": ExportMetadata,
    "duplicates.dismissed": DuplicateDismissalMetadata,
    "duplicates.dismissal_revoked": DuplicateDismissalMetadata,
    "export.backup": BackupMetadata,
    "records.bulk_updated": BulkMetadata,
    # Merges (#62): metadata {merged_id, merge_operation_id, fields_taken?}.
    "record.merged": AuditMetadata,
    "record.unmerged": AuditMetadata,
    "records.created_despite_duplicate": DuplicateMetadata,
    "audit.exported": ExportMetadata,
    # An IMAP mailbox (#126) adds {host}; never the user name's password.
    "mail_account.connected": MailAccountMetadata,
    "mail_account.password_updated": MailAccountMetadata,
    "mail_account.linked": MailAccountMetadata,
    "mail_account.unlinked": MailLifecycleMetadata,
    "mail_account.disconnected": MailLifecycleMetadata,
    "mail_account.connect_refused": MailConnectRefusedMetadata,
    "calendar.connected": CalendarMetadata,
    "calendar.share_changed": CalendarMetadata,
    "calendar.disconnected": CalendarMetadata,
    # "Möte bokat" (#128), target the deal: metadata {suggestion_id, stage_id, status?}.
    # `auto_moved` is the system's move ("Flytta automatiskt").
    "stage_suggestion.accepted": AuditMetadata,
    "stage_suggestion.dismissed": AuditMetadata,
    "stage_suggestion.auto_moved": AuditMetadata,
    "mail_tenant_consent.requested": TenantConsentMetadata,
    "mail_tenant_consent.granted": TenantConsentMetadata,
    "email_exclusion.removed": EmailExclusionMetadata,
    "email_message.purged": EmailPurgeMetadata,
    "email_draft.created": EmailDraftMetadata,
    "email_draft.marked_sent": DraftSentMetadata,
    "mail_preference.open_method_changed": OpenMethodChangedMetadata,
    "outreach_event.voided": OutreachVoidMetadata,
    "ops.restore": RestoreMetadata,
    "security.reencrypt": ReencryptMetadata,
    "security.export_rate_limited": ExportRateLimitMetadata,
    "gdpr.history_redacted": RedactionMetadata,
    "gdpr.record_erased": ErasureMetadata,
    "gdpr.export": GdprExportMetadata,
    "gdpr.erasure": GdprErasureMetadata,
    "privacy.retention_kept": RetentionKeptMetadata,
    # Mål (#99): the goal is the target; updated: {fields} (the names of what changed).
    "goal.created": AuditMetadata,
    "goal.updated": AuditMetadata,
    "goal.archived": AuditMetadata,
    "goal.restored": AuditMetadata,
    "privacy.dnc_override": DncOverrideMetadata,
    "gdpr.suppression_removed": SuppressionRemovedMetadata,
    "gdpr.erasure_replayed": GdprErasureMetadata,
    "import.created": ImportBatchMetadata,
    "import.source_added": ImportSourceMetadata,
    "import.personal_id_column_acknowledged": ImportPersonalIdMetadata,
    "import.cancelled": ImportPurgeMetadata,
    "import.staging_purged": ImportPurgeMetadata,
    # Newsletter consent (#138). opted_out: {person_id, count} (suppressions added);
    # existing_customer_set: {person_id, consent_id}; existing_customer_withdrawn:
    # {person_id, count}; suppression_added: {suppression_id, reason} (an admin block);
    # suppression_checked: {} (the address is never logged); consent_ip_purged: {count}.
    "newsletter.opted_out": NewsletterMetadata,
    "newsletter.existing_customer_set": NewsletterMetadata,
    "newsletter.existing_customer_withdrawn": NewsletterMetadata,
    "newsletter.suppression_added": NewsletterMetadata,
    "newsletter.suppression_checked": NewsletterMetadata,
    "newsletter.consent_ip_purged": NewsletterMetadata,
    "newsletter.signup_endpoint_created": NewsletterSignupMetadata,
    "newsletter.signup_endpoint_updated": NewsletterSignupMetadata,
    "newsletter.signup_secret_rotated": NewsletterSignupMetadata,
    "newsletter.unconfirmed_signup_purged": NewsletterSignupMetadata,
    # The newsletter ESP (#141): connected {provider}; updated {fields, key_changed};
    # disconnected {pending_erasures}; tested {ok, code}; sync_requested {};
    # sync_completed {counts}; sync_failed {code}; segment_* {segment_id, fields}.
    "esp.connected": EspMetadata,
    "esp.updated": EspMetadata,
    "esp.disconnected": EspMetadata,
    "esp.tested": EspMetadata,
    "esp.sync_requested": EspMetadata,
    "esp.sync_completed": EspSyncMetadata,
    "esp.sync_failed": EspMetadata,
    "esp.segment_created": EspMetadata,
    "esp.segment_updated": EspMetadata,
    "esp.segment_deleted": EspMetadata,
    # #142: webhook_registered / webhook_rotated {}; event_applied {event_type};
    # reconcile_completed {checked, applied, already}; reconcile_failed {code};
    # webhook_events_purged {count}.
    "esp.webhook_registered": EspEventMetadata,
    "esp.webhook_rotated": EspEventMetadata,
    "esp.event_applied": EspEventMetadata,
    "esp.reconcile_completed": EspEventMetadata,
    "esp.reconcile_failed": EspEventMetadata,
    "esp.webhook_events_purged": EspEventMetadata,
    "api_key.created": ApiKeyMetadata,
    "api_key.renamed": ApiKeyMetadata,
    "api_key.revoked": ApiKeyMetadata,
    # The Claude connector (#391).
    "mcp.enabled": McpConnectorMetadata,
    "mcp.disabled": McpConnectorMetadata,
    "mcp.write_enabled": McpConnectorMetadata,
    "mcp.write_disabled": McpConnectorMetadata,
    "mcp_grant.created": McpGrantMetadata,
    "mcp_grant.revoked": McpGrantMetadata,
    "mcp.tool_called": McpToolMetadata,
    "import_mapping.created": ImportMappingMetadata,
    "import_mapping.renamed": ImportMappingRenameMetadata,
    "import_mapping.deleted": ImportMappingMetadata,
    "import_mapping.restored": ImportMappingMetadata,
    "import.started": ImportStartedMetadata,
    "import.committed": ImportCommittedMetadata,
    "import.failed": ImportFailedMetadata,
    "import.undone": ImportUndoneMetadata,
    "org.gdpr_role_changed": GdprRoleMetadata,
    "privacy.dpa_accepted": DpaAcceptedMetadata,
    "org.offboarding_started": OffboardingMetadata,
    "org.offboarding_cancelled": OffboardingMetadata,
    "org.purged": OrgPurgedMetadata,
    "inbound.endpoint_created": InboundEndpointMetadata,
    "inbound.endpoint_updated": InboundEndpointUpdateMetadata,
    "inbound.secret_rotated": InboundSecretRotatedMetadata,
    "inbound.submission_retried": InboundRetryMetadata,
    "inbound.payloads_purged": InboundPurgeMetadata,
    "webhook.created": WebhookCreatedMetadata,
    "webhook.updated": WebhookUpdateMetadata,
    "webhook.enabled": WebhookUpdateMetadata,
    "webhook.disabled": WebhookUpdateMetadata,
    "webhook.deleted": WebhookMetadata,
    "webhook.tested": WebhookMetadata,
    "webhook.delivery_retried": WebhookRetryMetadata,
    "webhook.auto_disabled": WebhookAutoDisabledMetadata,
    "webhook.deliveries_purged": WebhookPurgeMetadata,
    "fortnox.enabled": FortnoxMetadata,
    "fortnox.disabled": FortnoxMetadata,
    "fortnox.connected": FortnoxConnectedMetadata,
    "fortnox.disconnected": FortnoxDisconnectedMetadata,
    "fortnox.refresh_failed": FortnoxRefreshFailedMetadata,
    "support.granted": SupportGrantMetadata,
    "support.revoked": AuditMetadata,
    "support.expired": SupportGrantMetadata,
    "support.session_started": SupportGrantMetadata,
}


def validate_metadata(action: str, metadata: dict[str, Any] | None) -> dict[str, Any]:
    """The metadata as stored, or raise UnknownAuditAction / pydantic.ValidationError."""
    try:
        model = CATALOG[action]
    except KeyError:
        raise UnknownAuditAction(action) from None
    return model.model_validate(metadata or {}).model_dump(mode="json")
