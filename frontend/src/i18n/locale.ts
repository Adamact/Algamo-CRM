<<<<<<< HEAD
import i18n, { DEFAULT_LOCALE, type Locale, SUPPORTED_LOCALES } from '@/i18n';
=======
import i18n from '@/i18n';
>>>>>>> origin/main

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
<<<<<<< HEAD

/**
 * The UI language (#134): the user's own choice (Profil → Språk), else the organization's
 * standard language, else Swedish. Unknown values count as no choice.
 */
export function resolveLocale(
  userChoice: string | null | undefined,
  orgDefault?: string | null,
): Locale {
  for (const value of [userChoice, orgDefault]) {
    if (value && (SUPPORTED_LOCALES as readonly string[]).includes(value)) return value as Locale;
  }
  return DEFAULT_LOCALE;
}

/** Switch the UI language when it differs; `<html lang>` follows (i18n/index.ts). */
export function applyLocale(locale: Locale): void {
  if (i18n.language !== locale) void i18n.changeLanguage(locale);
}
=======
>>>>>>> origin/main
