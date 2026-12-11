import { api } from '@/lib/api';
import type { UiFont } from '@/lib/uiFont';

/** The signed-in user's own preferences, stored on the account (all organizations). */
export interface MyPreferences {
  ui_font: UiFont;
}

export function saveMyPreferences(preferences: MyPreferences): Promise<MyPreferences> {
  return api('/me/preferences', { method: 'PUT', json: { ui_font: preferences.ui_font } });
}
