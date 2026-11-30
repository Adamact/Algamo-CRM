import 'i18next';

import type sv from './locales/sv.json';

// Typed translation keys: t('nav.companiez') is a compile error.
declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'translation';
    resources: {
      translation: typeof sv;
    };
  }
}
