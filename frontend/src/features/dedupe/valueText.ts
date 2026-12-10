import type { EntityField } from '@/api/meta';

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
