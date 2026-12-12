import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/** `.button--primary` has the same specificity as `.button`, so it only wins when it comes
 * later in the cascade. Defined in another stylesheet, the load order decided and the base
 * rule won on every page (#279). */
describe('button styles', () => {
  const src = join(__dirname, '..', '..');

  it('defines .button--primary only in Shell.css', () => {
    const files: string[] = [];
    const walk = (dir: string) => {
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name);
        if (entry.isDirectory()) walk(path);
        else if (
          entry.name.endsWith('.css') &&
          /\.button--primary\b/.test(readFileSync(path, 'utf-8'))
        ) {
          files.push(relative(src, path).replaceAll('\\', '/'));
        }
      }
    };
    walk(src);
    expect(files).toEqual(['components/shell/Shell.css']);
  });

  it('puts .button--primary after .button in Shell.css', () => {
    const css = readFileSync(join(__dirname, 'Shell.css'), 'utf-8');
    const base = css.search(/^\.button \{/m);
    const primary = css.search(/^\.button--primary \{/m);
    expect(base).toBeGreaterThanOrEqual(0);
    expect(primary).toBeGreaterThan(base);
  });
});
