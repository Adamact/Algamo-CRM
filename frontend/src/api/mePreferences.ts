import type { Locale } from '@/i18n';
import { api } from '@/lib/api';
import type { UiFont } from '@/lib/uiFont';

/** The signed-in user's own preferences, stored on the account (all organizations). */
export interface MyPreferences {
  ui_font: UiFont;
  /** Profil → Språk (#134); null: the organization's standard language. */
  locale: Locale | null;
}

/** Saves the given preferences; a field left out keeps its value. */
export function saveMyPreferences(preferences: Partial<MyPreferences>): Promise<MyPreferences> {
  return api('/me/preferences', { method: 'PUT', json: preferences });
}
