import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

import en from '@/i18n/locales/en.json';
import sv from '@/i18n/locales/sv.json';

/**
 * Supported UI locales. Swedish is the default and primary language; English (#134) is a
 * complete second catalogue with exactly the same keys (`npm run check-i18n`). Its terms
 * are in docs/i18n-glossary.md.
 */
export const SUPPORTED_LOCALES = ['sv', 'en'] as const;
export type Locale = (typeof SUPPORTED_LOCALES)[number];
export const DEFAULT_LOCALE: Locale = 'sv';

export const resources = {
  sv: { translation: sv },
  en: { translation: en },
} as const;

void i18n.use(initReactI18next).init({
  resources,
  lng: DEFAULT_LOCALE,
  fallbackLng: DEFAULT_LOCALE,
  supportedLngs: [...SUPPORTED_LOCALES],
  defaultNS: 'translation',
  // Resources are bundled, so initialisation is synchronous.
  initAsync: false,
  interpolation: {
    // React already escapes rendered values.
    escapeValue: false,
  },
});

i18n.on('languageChanged', (lng) => {
  document.documentElement.lang = lng;
});

export default i18n;
