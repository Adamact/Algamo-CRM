import i18n from '@/i18n';

/**
 * Registry entity labels (`<label_key>.singular` / `.definite`, e.g. "företag" /
 * "företaget"). The keys are added with each entity type; an unknown one falls back to
 * the entity type.
 */
export function entityLabel(
  labelKey: string,
  form: 'singular' | 'definite',
  fallback: string,
): string {
  const key = `${labelKey}.${form}`;
  return i18n.exists(key) ? String(i18n.t(key as never)) : fallback;
}

export function capitalize(text: string): string {
  return text ? text.charAt(0).toLocaleUpperCase('sv-SE') + text.slice(1) : text;
}
