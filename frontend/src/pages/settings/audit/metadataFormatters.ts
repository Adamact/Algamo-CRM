import { SUPPORT_LEVEL_KEYS } from '@/api/supportAccess';
import i18n from '@/i18n';
import { type Role, ROLES, roleLabel } from '@/org/roles';
import { intlLocale } from '@/i18n/locale';

/** One line of the expandable "Detaljer": a Swedish label and a value. */
export interface DetailLine {
  label: string;
  value: string;
}

type Formatter = (metadata: Record<string, unknown>) => DetailLine[];

const text = (value: unknown): string =>
  value === null || value === undefined
    ? ''
    : typeof value === 'string'
      ? value
      : JSON.stringify(value);

const line = (key: string, value: unknown): DetailLine => ({
  label: String(i18n.t(key as never)),
  value: text(value),
});

const role = (value: unknown): string =>
  ROLES.includes(value as Role) ? roleLabel(value as Role) : text(value);

const yesNo = (value: unknown) => String(i18n.t(value ? 'timeline.yes' : 'timeline.no'));

const supportLevel = (value: unknown): string =>
  value === 'read_only' || value === 'read_write'
    ? String(i18n.t(SUPPORT_LEVEL_KEYS[value]))
    : text(value);

/** **Öppna utkast i** (#75, #124) as the settings page names it. */
const OPEN_METHOD_KEYS = {
  outlook_web: 'fields.membership_mail_preference.default_open_method.outlook_web',
  gmail: 'fields.membership_mail_preference.default_open_method.gmail',
  eml: 'fields.membership_mail_preference.default_open_method.eml',
  mailto: 'fields.membership_mail_preference.default_open_method.mailto',
} as const;

const openMethod = (value: unknown): string =>
  typeof value === 'string' && Object.hasOwn(OPEN_METHOD_KEYS, value)
    ? String(i18n.t(OPEN_METHOD_KEYS[value as keyof typeof OPEN_METHOD_KEYS]))
    : text(value);

/** Sign-in providers (#7, #124) as the sessions page names them. */
const SIGN_IN_KEYS = {
  password: 'security.method.password',
  microsoft: 'security.method.microsoft',
  google: 'security.method.google',
} as const;

const signInMethod = (value: unknown): string =>
  typeof value === 'string' && Object.hasOwn(SIGN_IN_KEYS, value)
    ? String(i18n.t(SIGN_IN_KEYS[value as keyof typeof SIGN_IN_KEYS]))
    : text(value);

const dateTime = (value: unknown): string =>
  typeof value === 'string' ? new Date(value).toLocaleString(intlLocale()) : text(value);

/** support.* (#33): the level, the duration and when access ends. */
function supportLines(m: Record<string, unknown>): DetailLine[] {
  const lines: DetailLine[] = [];
  if (m.level !== undefined)
    lines.push(line('audit.viewer.details.supportLevel', supportLevel(m.level)));
  if (m.hours !== undefined) lines.push(line('audit.viewer.details.supportHours', m.hours));
  if (m.expires_at !== undefined) {
    lines.push(line('audit.viewer.details.supportExpiresAt', dateTime(m.expires_at)));
  }
  return lines;
}

/**
 * Per-action renderings of `metadata` (src/crm/audit/actions.py documents the keys).
 * Actions without one, and keys a formatter does not know, fall back to `key: value`.
 */
const changedFields = (m: Record<string, unknown>): DetailLine[] => [
  line(
    'audit.viewer.details.changedFields',
    Array.isArray(m.fields) ? m.fields.join(', ') : m.fields,
  ),
];

const FORMATTERS: Record<string, Formatter> = {
  'member.role_changed': (m) => [
    line('audit.viewer.details.fromRole', role(m.from_role)),
    line('audit.viewer.details.toRole', role(m.to_role)),
  ],
  'member.handover': (m) => [line('audit.viewer.details.recordCount', m.record_count)],
  'records.exported': (m) => [
    line('audit.viewer.details.rowCount', m.row_count),
    line('audit.viewer.details.format', m.format),
  ],
  'export.backup': (m) => [
    line(
      'audit.viewer.details.rowCounts',
      Object.entries((m.row_counts ?? {}) as Record<string, number>)
        .filter(([, n]) => n > 0)
        .map(([file, n]) => `${file}: ${n}`)
        .join(', '),
    ),
  ],
  'audit.exported': (m) => [
    line('audit.viewer.details.rowCount', m.row_count),
    line('audit.viewer.details.truncated', yesNo(m.truncated)),
  ],
  'gdpr.history_redacted': (m) => [
    line('audit.viewer.details.reason', m.reason),
    line('audit.viewer.details.historyRows', m.record_events),
    line('audit.viewer.details.auditRows', m.audit_rows),
  ],
  'gdpr.record_erased': (m) => [line('audit.viewer.details.reason', m.reason)],
  // A public API request (#136): the key's name and prefix, never the key.
  'http.request': (m) => {
    const key = m.api_key as { name?: string; prefix?: string } | undefined;
    if (!key?.name) return [];
    return [
      line('audit.viewer.details.apiKey', key.prefix ? `${key.name} (${key.prefix})` : key.name),
    ];
  },
  'inbound.endpoint_updated': (m) => changedFields(m),
  'inbound.secret_rotated': (m) => [
    line('audit.viewer.details.previousValidUntil', m.previous_valid_until),
  ],
  'inbound.payloads_purged': (m) => [
    line('audit.viewer.details.submissions', m.submissions),
    line('audit.viewer.details.retentionDays', m.retention_days),
  ],
  'webhook.updated': (m) => changedFields(m),
  'webhook.enabled': (m) => changedFields(m),
  'webhook.disabled': (m) => changedFields(m),
  'webhook.auto_disabled': (m) => [
    line('audit.viewer.details.consecutiveFailures', m.consecutive_failures),
  ],
  'webhook.deliveries_purged': (m) => [
    line('audit.viewer.details.deliveries', m.deliveries),
    line('audit.viewer.details.retentionDays', m.retention_days),
  ],
  'auth.signed_in': (m) => [line('audit.viewer.details.method', signInMethod(m.method))],
  'auth.sign_in_failed': (m) => [line('audit.viewer.details.method', signInMethod(m.method))],
  'auth.identity_linked': (m) => [line('audit.viewer.details.provider', signInMethod(m.provider))],
  'mail_preference.open_method_changed': (m) => [
    line('audit.viewer.details.fromOpenMethod', openMethod(m.from_method)),
    line('audit.viewer.details.toOpenMethod', openMethod(m.to_method)),
  ],
  'support.granted': (m) => supportLines(m),
  'support.session_started': (m) => supportLines(m),
  'support.expired': (m) => supportLines(m),
};

/** Keys rendered by a formatter, or never shown (internal ids). */
const HANDLED: Record<string, readonly string[]> = {
  'member.role_changed': ['from_role', 'to_role'],
  'member.handover': ['record_count', 'to_user_id'],
  'records.exported': ['row_count', 'format', 'entity_type', 'selected_only'],
  'export.backup': ['row_counts'],
  'audit.exported': ['row_count', 'truncated', 'format', 'filter'],
  'gdpr.history_redacted': ['reason', 'record_events', 'audit_rows'],
  'gdpr.record_erased': ['reason', 'table'],
  'http.request': ['path_ids', 'api_key'],
  'privacy.dnc_override': ['draft_id'],
  'gdpr.suppression_removed': ['email_hash'],
  'duplicates.dismissed': ['record_a_id', 'record_b_id'],
  'duplicates.dismissal_revoked': ['record_a_id', 'record_b_id'],
  'inbound.endpoint_created': ['endpoint_id'],
  'inbound.endpoint_updated': ['endpoint_id', 'fields'],
  'inbound.secret_rotated': ['endpoint_id', 'previous_valid_until'],
  'inbound.submission_retried': ['endpoint_id', 'submission_id'],
  'inbound.payloads_purged': ['submissions', 'retention_days'],
  'webhook.created': ['endpoint_id', 'gdpr_confirmed'],
  'webhook.updated': ['endpoint_id', 'fields'],
  'webhook.enabled': ['endpoint_id', 'fields'],
  'webhook.disabled': ['endpoint_id', 'fields'],
  'webhook.deleted': ['endpoint_id'],
  'webhook.tested': ['endpoint_id'],
  'webhook.delivery_retried': ['endpoint_id', 'delivery_id'],
  'webhook.auto_disabled': ['endpoint_id', 'consecutive_failures'],
  'webhook.deliveries_purged': ['deliveries', 'retention_days'],
  'fortnox.enabled': ['connection_id'],
  'fortnox.disabled': ['connection_id'],
  'fortnox.connected': ['connection_id', 'scopes'],
  'fortnox.disconnected': ['connection_id', 'revoked'],
  'fortnox.refresh_failed': ['connection_id', 'reason'],
  'auth.signed_in': ['method'],
  'auth.sign_in_failed': ['method'],
  'auth.identity_linked': ['provider', 'user_id'],
  'mail_preference.open_method_changed': ['from_method', 'to_method'],
  'support.granted': ['level', 'hours', 'expires_at', 'granted_to_user_id'],
  'support.session_started': ['level', 'expires_at'],
  'support.expired': ['expires_at', 'granted_to_user_id'],
  // The target is the deal; the rest are internal ids and what the action already says.
  'stage_suggestion.accepted': ['suggestion_id', 'stage_id', 'status'],
  'stage_suggestion.dismissed': ['suggestion_id', 'stage_id', 'status'],
  'stage_suggestion.auto_moved': ['suggestion_id', 'stage_id'],
};

export function formatMetadata(action: string, metadata: Record<string, unknown>): DetailLine[] {
  if (metadata.redacted === true) {
    return [
      {
        label: String(i18n.t('audit.viewer.details.metadata')),
        value: String(i18n.t('timeline.redacted')),
      },
    ];
  }
  const formatted = FORMATTERS[action]?.(metadata) ?? [];
  const handled = new Set(HANDLED[action] ?? []);
  const rest = Object.entries(metadata)
    .filter(([key]) => !handled.has(key))
    .map(([key, value]) => ({ label: key, value: text(value) }));
  return [...formatted.filter((entry) => entry.value !== ''), ...rest];
}
