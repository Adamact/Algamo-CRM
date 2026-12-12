import i18n from '@/i18n';

const INTL_LOCALE: Record<string, string> = { sv: 'sv-SE', en: 'en-GB' };

/**
 * The `Intl` locale of the UI language (#134): `sv-SE`, or `en-GB` for English. Dates,
 * numbers and money shown to the user follow it. ISO dates (`sv-SE` formats them as
 * `YYYY-MM-DD`), case mapping and the amount input stay `sv-SE` on purpose.
 */
export function intlLocale(): string {
  return INTL_LOCALE[i18n.resolvedLanguage ?? i18n.language] ?? 'sv-SE';
}

/** A formatter made once per UI locale: `const percent = perLocale((l) => new Intl.NumberFormat(l))`. */
export function perLocale<T>(make: (locale: string) => T): () => T {
  const cache = new Map<string, T>();
  return () => {
    const locale = intlLocale();
    let value = cache.get(locale);
    if (value === undefined) {
      value = make(locale);
      cache.set(locale, value);
    }
    return value;
  };
}
