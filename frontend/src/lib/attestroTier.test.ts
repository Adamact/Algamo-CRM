import { describe, expect, it } from 'vitest';

import cases from '../../../tests/fixtures/attestro_tier_cases.json';
import { suggestAttestroTier } from './attestroTier';

const HINT = {
  tiers: [
    { max: 100, value: 'tier_100' },
    { max: 300, value: 'tier_300' },
    { max: 750, value: 'tier_750' },
    { max: 1500, value: 'tier_1500' },
  ],
  above: 'enterprise',
};

describe('suggestAttestroTier', () => {
  it.each(cases.cases)('$invoices_per_month -> $expected', ({ invoices_per_month, expected }) => {
    expect(suggestAttestroTier(invoices_per_month, HINT)).toBe(expected);
  });
});
