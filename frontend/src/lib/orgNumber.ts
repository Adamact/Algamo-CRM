/**
 * Organisationsnummer for instant feedback in forms (#34): a mirror of
 * src/crm/domain/org_number.py. The server stays authoritative; both pass the shared
 * vectors in tests/fixtures/org_number_cases.json.
 */

export type OrgNumberKind = 'legal_entity' | 'personal_identity_number';
export type OrgNumberReason = 'empty' | 'format' | 'checksum';

export type OrgNumberResult =
  | {
      ok: true;
      value: string;
      formatted: string;
      kind: OrgNumberKind;
      groupKey: OrgGroupKey | null;
    }
  | { ok: false; reason: OrgNumberReason };

/** First digit of a legal entity's number -> its group (an i18n key, never stored). */
export const ORG_GROUP_KEYS = {
  '1': 'companies.orgGroup.estate',
  '2': 'companies.orgGroup.public',
  '3': 'companies.orgGroup.foreign',
  '5': 'companies.orgGroup.limited',
  '6': 'companies.orgGroup.simple',
  '7': 'companies.orgGroup.economic',
  '8': 'companies.orgGroup.nonprofit',
  '9': 'companies.orgGroup.partnership',
} as const;

export type OrgGroupKey = (typeof ORG_GROUP_KEYS)[keyof typeof ORG_GROUP_KEYS];

// Spaces, non-breaking spaces, hyphen, en dash and plus.
const STRIP = /[\s\u00a0\u202f\-\u2013+]/g;

export function normalizeOrgNumber(value: string): string | null {
  const digits = value.trim().replace(STRIP, '');
  if (!/^[0-9]+$/.test(digits)) return null;
  const ten =
    digits.length === 12 && ['16', '19', '20'].includes(digits.slice(0, 2))
      ? digits.slice(2)
      : digits;
  return ten.length === 10 ? ten : null;
}

export function luhnValid(digits: string): boolean {
  let total = 0;
  for (let index = 0; index < digits.length; index += 1) {
    const product = Number(digits[index]) * (index % 2 === 0 ? 2 : 1);
    total += product > 9 ? product - 9 : product;
  }
  return total % 10 === 0;
}

/** The check digit that makes `nine` Luhn-valid (tests and fictional data). */
export function checkDigit(nine: string): string {
  return '0123456789'.split('').find((digit) => luhnValid(nine + digit)) ?? '0';
}

export function formatOrgNumber(value: string): string {
  return `${value.slice(0, 6)}-${value.slice(6)}`;
}

function kindOf(digits: string): OrgNumberKind | null {
  const month = Number(digits.slice(2, 4));
  if (month >= 20) return 'legal_entity';
  const day = Number(digits.slice(4, 6));
  // A personnummer, or a samordningsnummer (day + 60).
  if (month >= 1 && month <= 12 && ((day >= 1 && day <= 31) || (day >= 61 && day <= 91))) {
    return 'personal_identity_number';
  }
  return null;
}

function isGroupDigit(digit: string): digit is keyof typeof ORG_GROUP_KEYS {
  return Object.hasOwn(ORG_GROUP_KEYS, digit);
}

export function validateOrgNumber(value: string | null | undefined): OrgNumberResult {
  if (!value || !value.trim()) return { ok: false, reason: 'empty' };
  const digits = normalizeOrgNumber(value);
  if (digits === null) return { ok: false, reason: 'format' };
  const kind = kindOf(digits);
  if (kind === null) return { ok: false, reason: 'format' };
  if (!luhnValid(digits)) return { ok: false, reason: 'checksum' };
  const first = digits.charAt(0);
  return {
    ok: true,
    value: digits,
    formatted: formatOrgNumber(digits),
    kind,
    groupKey: kind === 'legal_entity' && isGroupDigit(first) ? ORG_GROUP_KEYS[first] : null,
  };
}
