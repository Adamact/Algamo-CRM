import i18n from '@/i18n';

/**
 * Swedish labels of the audit actions in src/crm/audit/actions.py (the audit log viewer,
 * #27). tests/unit/test_audit_actions.py checks that every catalog action has one.
 */
const ACTION_KEYS = {
  'http.request': 'audit.actions.http.request',
  'auth.signed_in': 'audit.actions.auth.signed_in',
  'auth.signed_out': 'audit.actions.auth.signed_out',
  'auth.sign_in_failed': 'audit.actions.auth.sign_in_failed',
  'auth.password_reset_link_created': 'audit.actions.auth.password_reset_link_created',
  'auth.password_reset_completed': 'audit.actions.auth.password_reset_completed',
  'auth.session_revoked': 'audit.actions.auth.session_revoked',
  'auth.sessions_revoked_others': 'audit.actions.auth.sessions_revoked_others',
  'auth.sessions_revoked_by_operator': 'audit.actions.auth.sessions_revoked_by_operator',
  'auth.login_throttled': 'audit.actions.auth.login_throttled',
  'member.invited': 'audit.actions.member.invited',
  'member.joined': 'audit.actions.member.joined',
  'member.role_changed': 'audit.actions.member.role_changed',
  'member.deactivated': 'audit.actions.member.deactivated',
  'member.reactivated': 'audit.actions.member.reactivated',
  'member.left': 'audit.actions.member.left',
  'member.handover': 'audit.actions.member.handover',
  'member.password_reset_link_created': 'audit.actions.member.password_reset_link_created',
  'invite.rotated': 'audit.actions.invite.rotated',
  'invite.revoked': 'audit.actions.invite.revoked',
  'org.created': 'audit.actions.org.created',
  'admin.user_deactivated': 'audit.actions.admin.user_deactivated',
  'admin.user_reactivated': 'audit.actions.admin.user_reactivated',
  'org.settings_updated': 'audit.actions.org.settings_updated',
  'quotes.backfilled': 'audit.actions.quotes.backfilled',
  'follow_up.recomputed': 'audit.actions.follow_up.recomputed',
  'follow_up.created': 'audit.actions.follow_up.created',
  'follow_up.snoozed': 'audit.actions.follow_up.snoozed',
  'follow_up.skipped': 'audit.actions.follow_up.skipped',
  'follow_up.completed': 'audit.actions.follow_up.completed',
  'follow_up.marked_replied': 'audit.actions.follow_up.marked_replied',
  'follow_up.reassigned': 'audit.actions.follow_up.reassigned',
  'follow_up.sequence_closed': 'audit.actions.follow_up.sequence_closed',
  'follow_up.sequence_continued': 'audit.actions.follow_up.sequence_continued',
  'follow_up.cancelled': 'audit.actions.follow_up.cancelled',
  'follow_up.undone': 'audit.actions.follow_up.undone',
  'follow_up.bulk_snooze': 'audit.actions.follow_up.bulk_snooze',
  'follow_up.bulk_complete': 'audit.actions.follow_up.bulk_complete',
  'follow_up.bulk_reassign': 'audit.actions.follow_up.bulk_reassign',
  'org.slug_changed': 'audit.actions.org.slug_changed',
  'records.exported': 'audit.actions.records.exported',
  'records.bulk_updated': 'audit.actions.records.bulk_updated',
  'record.merged': 'audit.actions.record.merged',
  'record.unmerged': 'audit.actions.record.unmerged',
  'records.created_despite_duplicate': 'audit.actions.records.created_despite_duplicate',
  'audit.exported': 'audit.actions.audit.exported',
  'mail_account.connected': 'audit.actions.mail_account.connected',
  'mail_account.linked': 'audit.actions.mail_account.linked',
  'mail_account.unlinked': 'audit.actions.mail_account.unlinked',
  'mail_account.disconnected': 'audit.actions.mail_account.disconnected',
  'mail_tenant_consent.requested': 'audit.actions.mail_tenant_consent.requested',
  'mail_tenant_consent.granted': 'audit.actions.mail_tenant_consent.granted',
  'email_exclusion.removed': 'audit.actions.email_exclusion.removed',
  'email_message.purged': 'audit.actions.email_message.purged',
  'email_draft.created': 'audit.actions.email_draft.created',
  'email_draft.marked_sent': 'audit.actions.email_draft.marked_sent',
  'outreach_event.voided': 'audit.actions.outreach_event.voided',
  'ops.restore': 'audit.actions.ops.restore',
  'security.reencrypt': 'audit.actions.security.reencrypt',
  'security.export_rate_limited': 'audit.actions.security.export_rate_limited',
  'gdpr.history_redacted': 'audit.actions.gdpr.history_redacted',
  'gdpr.record_erased': 'audit.actions.gdpr.record_erased',
  'gdpr.export': 'audit.actions.gdpr.export',
  'gdpr.erasure': 'audit.actions.gdpr.erasure',
  'privacy.retention_kept': 'audit.actions.privacy.retention_kept',
  'gdpr.erasure_replayed': 'audit.actions.gdpr.erasure_replayed',
  'import.created': 'audit.actions.import.created',
  'import.source_added': 'audit.actions.import.source_added',
  'import.personal_id_column_acknowledged': 'audit.actions.import.personal_id_column_acknowledged',
  'import.cancelled': 'audit.actions.import.cancelled',
  'import.staging_purged': 'audit.actions.import.staging_purged',
} as const;

export type AuditAction = keyof typeof ACTION_KEYS;

/** Every catalog action, in catalog order (the Granskningslogg's Händelsetyp filter). */
export const AUDIT_ACTIONS = Object.keys(ACTION_KEYS) as AuditAction[];

/** The label of an audit action; unknown actions are shown as their code. */
export function auditActionLabel(action: string): string {
  return Object.hasOwn(ACTION_KEYS, action) ? i18n.t(ACTION_KEYS[action as AuditAction]) : action;
}
