import { validateOrgNumber } from '@/lib/orgNumber';

/** What a column's values look like, when at least SNIFF_SHARE of them agree. */
export type SniffKind = 'email' | 'org_number' | 'linkedin' | 'url' | 'phone';

/** At least this share of the non-empty sample values must agree (80 %). */
export const SNIFF_SHARE = 0.8;

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const LINKEDIN = /^(https?:\/\/)?([a-z]{2,3}\.)?linkedin\.com\/(in|company|pub)\//i;
const URL_LIKE = /^(https?:\/\/)?(www\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(\/\S*)?$/i;
// Swedish and international numbers: 0…, +46…, 0046…; 7 to 15 digits with spaces, dashes,
// dots, slashes or parentheses.
const PHONE_CHARS = /^\+?[\d\s\-./()]+$/;

function isPhone(value: string): boolean {
  if (!PHONE_CHARS.test(value)) return false;
  const digits = value.replace(/\D/g, '');
  if (digits.length < 7 || digits.length > 15) return false;
  return value.trim().startsWith('+') || digits.startsWith('0');
}

function isOrgNumber(value: string): boolean {
  const result = validateOrgNumber(value);
  return result.ok && result.kind === 'legal_entity';
}

const CHECKS: readonly [SniffKind, (value: string) => boolean][] = [
  ['email', (value) => EMAIL.test(value)],
  ['org_number', isOrgNumber],
  ['linkedin', (value) => LINKEDIN.test(value)],
  ['url', (value) => !EMAIL.test(value) && URL_LIKE.test(value) && !/^\d+([.,]\d+)*$/.test(value)],
  ['phone', isPhone],
];

/** The kind most of a column's values have (>= 80 % of the non-empty ones), or null. */
export function sniffColumn(values: readonly string[]): SniffKind | null {
  const present = values.map((value) => value.trim()).filter(Boolean);
  if (present.length === 0) return null;
  for (const [kind, check] of CHECKS) {
    const hits = present.filter(check).length;
    if (hits / present.length >= SNIFF_SHARE) return kind;
  }
  return null;
}
