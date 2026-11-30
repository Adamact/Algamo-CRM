/** The eight accent presets an organization can pick (organizations.accent_color). */
export const ACCENT_COLORS = {
  slate: '#475569',
  blue: '#2563eb',
  green: '#15803d',
  amber: '#b45309',
  red: '#dc2626',
  violet: '#7c3aed',
  teal: '#0f766e',
  pink: '#be185d',
} as const;

export type AccentColor = keyof typeof ACCENT_COLORS;

export const ACCENT_NAMES = Object.keys(ACCENT_COLORS) as AccentColor[];

export function accentHex(name: string): string {
  return Object.hasOwn(ACCENT_COLORS, name)
    ? ACCENT_COLORS[name as AccentColor]
    : ACCENT_COLORS.slate;
}
