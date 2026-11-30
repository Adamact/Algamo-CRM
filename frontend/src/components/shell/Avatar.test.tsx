import { describe, expect, it } from 'vitest';

import { initials } from '@/components/shell/Avatar';

describe('initials', () => {
  it.each([
    ['Anna Berg', 'AB'],
    ['Älgamo', 'ÄL'],
    ['  örjan   åström ', 'ÖÅ'],
    ['Exempel Bygg & Service Aktiebolag i Östersund', 'EB'],
    ['', '?'],
  ])('%s -> %s', (name, expected) => {
    expect(initials(name)).toBe(expected);
  });
});
