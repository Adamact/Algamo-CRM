import { describe, expect, it } from 'vitest';

import vectors from '../../../tests/fixtures/org_number_cases.json';
import {
  checkDigit,
  formatOrgNumber,
  luhnValid,
  normalizeOrgNumber,
  validateOrgNumber,
} from '@/lib/orgNumber';

/*
 * The same vectors as tests/unit/test_org_number.py. No real organisationsnummer or
 * personnummer is in the repo (R2): the check digit is computed from fictional bases here.
 */
interface Case {
  name: string;
  input: string;
  base?: string;
  check?: 'wrong';
  expect: { ok: true; kind: string; group_key: string | null } | { ok: false; reason: string };
}

function expand(testCase: Case): { text: string; full: string | null } {
  if (!testCase.base) return { text: testCase.input, full: null };
  let digit = checkDigit(testCase.base);
  if (testCase.check === 'wrong') digit = String((Number(digit) + 1) % 10);
  const full = testCase.base + digit;
  const text = testCase.input
    .replaceAll('{d10}', full)
    .replaceAll('{d6}', full.slice(0, 6))
    .replaceAll('{d4}', full.slice(6));
  return { text, full };
}

describe('validateOrgNumber (shared vectors)', () => {
  it.each((vectors.cases as Case[]).map((c) => [c.name, c] as const))('%s', (_, testCase) => {
    const { text, full } = expand(testCase);
    const result = validateOrgNumber(text);
    const { expect: expected } = testCase;

    expect(result.ok).toBe(expected.ok);
    if (result.ok && expected.ok) {
      expect(result.value).toBe(full);
      expect(result.formatted).toBe(formatOrgNumber(full ?? ''));
      expect(result.kind).toBe(expected.kind);
      expect(result.groupKey).toBe(expected.group_key);
      const once = formatOrgNumber(normalizeOrgNumber(text) ?? '');
      expect(formatOrgNumber(normalizeOrgNumber(once) ?? '')).toBe(once);
    } else if (!result.ok && !expected.ok) {
      expect(result.reason).toBe(expected.reason);
    }
  });

  it('treats null as empty and finds check digits', () => {
    expect(validateOrgNumber(null)).toEqual({ ok: false, reason: 'empty' });
    for (const nine of ['462000123', '000000000', '999999999']) {
      expect(luhnValid(nine + checkDigit(nine))).toBe(true);
    }
  });
});
