import { describe, expect, it } from 'vitest';

import vectors from '../../../../tests/fixtures/normalize/vectors.json';
import { escapeCsvCell } from './csvEscape';
import { looksLikePersonalId } from './personalId';

/**
 * The same vectors as tests/unit/test_normalize.py, so the browser twins cannot drift
 * from the server (#53). In personal_id inputs `?` is the correct check digit and `!` a
 * wrong one, filled in here: no valid personnummer is stored in the repository (R2).
 */
function luhnValid(digits: string): boolean {
  let total = 0;
  for (let index = 0; index < digits.length; index += 1) {
    const product = Number(digits[index]) * (index % 2 === 0 ? 2 : 1);
    total += product > 9 ? product - 9 : product;
  }
  return total % 10 === 0;
}

function fillCheckDigit(template: string): string {
  const marker = template.includes('?') ? '?' : template.includes('!') ? '!' : null;
  if (!marker) return template;
  for (let digit = 0; digit <= 9; digit += 1) {
    const candidate = template.replace(marker, String(digit));
    const core = candidate.replace(/\D/g, '').slice(-10);
    if (luhnValid(core)) {
      return marker === '?' ? candidate : template.replace(marker, String((digit + 1) % 10));
    }
  }
  throw new Error(template);
}

describe('escapeCsvCell', () => {
  it.each(vectors.csv_escape)('escapes $input', ({ input, expected }) => {
    expect(escapeCsvCell(input)).toBe(expected);
  });
});

describe('looksLikePersonalId', () => {
  it.each(vectors.personal_id)('recognizes $input', ({ input, expected }) => {
    expect(looksLikePersonalId(fillCheckDigit(input))).toBe(expected);
  });
});
