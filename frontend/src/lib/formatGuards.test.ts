import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * `formatDate` follows the UI language (`14 Dec 2026` in English), so a value to compare,
 * send or put in a date input is `isoDate`; and shown text follows the UI language, so no
 * `Intl` formatter for display is pinned to Swedish. Both slipped through because every
 * test runs in Swedish (#395).
 */
const FORBIDDEN: [string, RegExp][] = [
  ['formatDate of now (use isoDate)', /formatDate\(\s*(new Date\(\s*\)|now\b|today\b)/],
  [
    'formatDate parsed as a value (use isoDate)',
    /formatDate\([^()]*(\([^()]*\))?[^()]*\)\.(split|slice)\(/,
  ],
  [
    "a relative-time or list formatter pinned to 'sv' (use formatRelativeUnit/formatList)",
    /new Intl\.(RelativeTimeFormat|ListFormat)\(\s*['"]sv/,
  ],
];

describe('formatting guards (#395)', () => {
  const src = join(__dirname, '..');

  it('keeps display formatting out of values and pinned Swedish formatters out of src', () => {
    const found: string[] = [];
    const walk = (dir: string) => {
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name);
        if (entry.isDirectory()) {
          walk(path);
        } else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) {
          const text = readFileSync(path, 'utf-8');
          for (const [what, pattern] of FORBIDDEN) {
            if (pattern.test(text))
              found.push(`${relative(src, path).replaceAll('\\', '/')}: ${what}`);
          }
        }
      }
    };
    walk(src);
    expect(found).toEqual([]);
  });
});
