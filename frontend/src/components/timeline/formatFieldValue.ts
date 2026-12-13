import type { FieldMeta } from '@/api/meta';
import type { TimelineRecord, TimelineUser } from '@/api/timeline';
import { REGISTRY_LABEL_KEYS, type RegistryLabelKey } from '@/components/timeline/registryLabels';
import i18n from '@/i18n';
import { formatMoney } from '@/lib/format';
import { intlLocale } from '@/i18n/locale';
import { systemLabel } from '@/lib/systemValues';

export const LONGTEXT_PREVIEW = 200;

const KNOWN_KEYS = new Set<string>(REGISTRY_LABEL_KEYS);

/** A registry catalogue key from the API in Swedish; unknown keys are shown as is. */
export function registryLabel(key: string | undefined, fallback: string): string {
  return key && KNOWN_KEYS.has(key) ? i18n.t(key as RegistryLabelKey) : fallback;
}

export interface ValueContext {
  users: Record<string, TimelineUser>;
  /** Relation fields' records by id (#36); a missing one shows its stored value. */
  records?: Record<string, TimelineRecord>;
  currency: string;
  timeZone: string;
}

export interface FormattedValue {
  text: string;
  /** The whole value when `text` is shortened (long texts: "Visa allt"). */
  full?: string;
}

function isMarker(value: unknown, key: 'redacted' | 'truncated'): boolean {
  return (
    typeof value === 'object' && value !== null && (value as Record<string, unknown>)[key] === true
  );
}

/** "Anna Berg", "Anna Berg (inaktiv)", or "Tidigare medlem" for a user that is gone. */
export function userName(user: TimelineUser | undefined): string {
  if (!user || user.unknown || !user.name) return i18n.t('timeline.formerMember');
  return user.inactive ? i18n.t('timeline.inactive', { name: user.name }) : user.name;
}

function formatDateValue(value: string, timeZone: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value; // a civil date stays as it is
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(intlLocale(), {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(date);
}

function plain(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value);
}

/** One old or new value in the expanded change list, formatted by its field type. */
export function formatFieldValue(
  value: unknown,
  meta: FieldMeta | undefined,
  ctx: ValueContext,
): FormattedValue {
  if (value === null || value === undefined || value === '') {
    return { text: i18n.t('timeline.emptyValue') };
  }
  if (isMarker(value, 'redacted')) return { text: i18n.t('timeline.redacted') };
  if (isMarker(value, 'truncated')) return { text: i18n.t('timeline.truncated') };

  switch (meta?.type) {
    case 'select': {
      // An option that no longer exists shows its stored value.
      const orgLabel = meta.option_labels?.[String(value)];
      if (orgLabel !== undefined) return { text: orgLabel };
      const key = meta.options?.[String(value)];
      return { text: registryLabel(key, String(value)) };
    }
    case 'user':
      return { text: userName(ctx.users[String(value)]) };
    case 'relation': {
      const record = ctx.records?.[String(value)];
      if (!record?.name) return { text: plain(value) };
      const name = systemLabel(i18n.t, record.system_key, record.name);
      return { text: record.deleted ? i18n.t('records.deletedName', { name }) : name };
    }
    case 'money':
      try {
        return { text: formatMoney(value as string | number, ctx.currency) };
      } catch {
        return { text: plain(value) };
      }
    case 'money_minor':
      // Öre in the database (#37).
      return Number.isFinite(Number(value))
        ? { text: formatMoney(Number(value) / 100, ctx.currency) }
        : { text: plain(value) };
    case 'date':
      return {
        text: typeof value === 'string' ? formatDateValue(value, ctx.timeZone) : plain(value),
      };
    case 'boolean':
      return { text: i18n.t(value ? 'timeline.yes' : 'timeline.no') };
    case 'longtext': {
      const text = plain(value);
      return text.length > LONGTEXT_PREVIEW
        ? { text: `${text.slice(0, LONGTEXT_PREVIEW)}…`, full: text }
        : { text };
    }
    default:
      return { text: plain(value) };
  }
}

/** "Fas", or "Inställningar: followUp" for a key of an expanded json field. */
export function fieldLabel(field: string, fields: Record<string, FieldMeta> | undefined): string {
  const [base = field, key] = field.split('.', 2);
  // A custom field (#47): its own label, also after it was deactivated.
  const custom = key ? fields?.[base]?.custom?.[key] : undefined;
  if (custom) return custom.label;
  const label = registryLabel(fields?.[base]?.label_key, base);
  return key ? `${label}: ${key}` : label;
}

const CUSTOM_TYPES: Record<string, FieldMeta['type']> = {
  money: 'money_minor',
  date: 'date',
  boolean: 'boolean',
  long_text: 'longtext',
  user: 'user',
};

/** The value format of a history change's field; custom fields (#47) by their type. */
export function changeMeta(
  field: string,
  fields: Record<string, FieldMeta> | undefined,
): FieldMeta | undefined {
  const [base = field, key] = field.split('.', 2);
  const meta = fields?.[base];
  const custom = key ? meta?.custom?.[key] : undefined;
  if (!custom || !meta) return meta;
  return { ...meta, type: CUSTOM_TYPES[custom.type] ?? 'text', options: null };
}
