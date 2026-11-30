import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

import sv from '@/i18n/locales/sv.json';

/**
 * Supported UI locales. Adding English later means: add `locales/en.json`,
 * register it below and add `'en'` here (plus a locale switch).
 */
export const SUPPORTED_LOCALES = ['sv'] as const;
export type Locale = (typeof SUPPORTED_LOCALES)[number];
export const DEFAULT_LOCALE: Locale = 'sv';

export const resources = {
  sv: { translation: sv },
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
