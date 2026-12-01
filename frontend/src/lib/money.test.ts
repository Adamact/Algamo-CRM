import { describe, expect, it } from 'vitest';

import vectors from '../../../tests/fixtures/money_cases.json';
import {
  amountInput,
  type AmountInterval,
  annualizedAmount,
  formatAmount,
  parseSwedishAmount,
} from '@/lib/money';

/** The same vectors as tests/unit/test_money.py. */
describe('parseSwedishAmount (shared vectors)', () => {
  it.each(vectors.parse as [string, number | null][])('%j -> %j', (text, ore) => {
    expect(parseSwedishAmount(text)).toBe(ore);
  });
});

describe('annualizedAmount (shared vectors)', () => {
  it.each(vectors.annualized as [[number | null, AmountInterval], number | null][])(
    '%j -> %j',
    ([minor, interval], ore) => {
      expect(annualizedAmount(minor, interval)).toBe(ore);
    },
  );
});

describe('formatAmount', () => {
  const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, ' ');

  it('writes sv-SE amounts with the period', () => {
    expect(plain(formatAmount(1_200_000))).toBe('12 000 kr');
    expect(plain(formatAmount(99_000, 'SEK', 'monthly'))).toBe('990 kr/mån');
    expect(plain(formatAmount(1_188_000, 'SEK', 'yearly'))).toBe('11 880 kr/år');
    expect(plain(formatAmount(99_050))).toBe('990,50 kr');
  });

  it('round-trips through the input format', () => {
    expect(amountInput(199_050)).toBe('1 990,50');
    expect(parseSwedishAmount(amountInput(199_050))).toBe(199_050);
    expect(amountInput(null)).toBe('');
  });
});
