import { readStorage, writeStorage } from '@/lib/storage';

/**
 * The user's interface font (Inställningar → Utseende). System font stacks only, no web
 * fonts: each key is a `--font-stack-<key>` in styles/tokens.css, and every key but
 * `system` overrides `--font-sans` under `:root[data-font='<key>']`. Same keys and order
 * as `crm.auth.preferences.UI_FONTS` (tests/unit/test_ui_fonts.py checks).
 */
export const UI_FONTS = ['system', 'serif', 'rounded', 'legible', 'mono'] as const;

export type UiFont = (typeof UI_FONTS)[number];

export const DEFAULT_UI_FONT: UiFont = 'system';

/** Remembers the last font on this device, so the next page load starts with it. */
export const UI_FONT_STORAGE_KEY = 'crm.uiFont';

export function isUiFont(value: unknown): value is UiFont {
  return typeof value === 'string' && (UI_FONTS as readonly string[]).includes(value);
}

/** Draw the whole app in `font` now, and remember it on this device. */
export function applyUiFont(font: UiFont): void {
  document.documentElement.dataset.font = font;
  writeStorage(UI_FONT_STORAGE_KEY, font);
}

/**
 * Before the first render (main.tsx): the font remembered on this device, so there is no
 * flash of the default font. The session's value wins once it has loaded.
 */
export function applyRememberedUiFont(): void {
  const remembered = readStorage(UI_FONT_STORAGE_KEY);
  document.documentElement.dataset.font = isUiFont(remembered) ? remembered : DEFAULT_UI_FONT;
}
