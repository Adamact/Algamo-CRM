import type { EntityField } from '@/api/meta';
import type { RecordRow } from '@/api/records';

/** A record field's value as plain text, for the merge dialog's side-by-side choice. */
export function valueText(
  value: unknown,
  field: EntityField | undefined,
  t: (key: string) => string,
): string {
  if (value === null || value === undefined || value === '') return '–';
  if (Array.isArray(value)) {
    return value.map((item) => valueText(item, field, t)).join(', ') || '–';
  }
  if (typeof value === 'boolean') return t(value ? 'dedupe.yes' : 'dedupe.no');
  if (typeof value === 'object') {
    const named = value as { name?: unknown; display_name?: unknown; label?: unknown };
    const text = named.name ?? named.display_name ?? named.label;
    return typeof text === 'string' ? text : JSON.stringify(value);
  }
  const option = field?.options?.find((o) => o.value === String(value));
  if (option) return option.label ?? (option.label_key ? t(option.label_key) : option.value);
  return String(value);
}

/**
 * A record's field as the record page shows it: the owner's name rather than a user id,
 * the formatted organisationsnummer and telephone numbers rather than the stored ones.
 */
export function shownValue(
  row: RecordRow | undefined,
  name: string,
  field: EntityField | undefined,
  t: (key: string) => string,
): string {
  if (!row) return '–';
  const value = row[name];
  if (value === null || value === undefined || value === '') return '–';
  if (field?.type === 'user' || name.endsWith('_user_id')) {
    const owner = name === 'owner_user_id' ? (row.owner as { name?: unknown } | null) : null;
    const display = row[`${name}_display`] ?? owner?.name;
    return typeof display === 'string' && display ? display : t('dedupe.unknownUser');
  }
  for (const suffix of ['_formatted', '_display']) {
    const shown = row[`${name}${suffix}`];
    if (typeof shown === 'string' && shown) return shown;
  }
  return valueText(value, field, t);
}
