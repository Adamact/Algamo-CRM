/**
 * Swedish amounts (#37): a mirror of src/crm/domain/money.py. Amounts are integer öre;
 * both sides pass tests/fixtures/money_cases.json.
 */
import i18n from '@/i18n';
import { intlLocale } from '@/i18n/locale';

export type AmountInterval = 'one_time' | 'monthly' | 'yearly';

// Space, U+00A0 and U+202F: Intl.NumberFormat('sv-SE') writes the last two and people
// paste them back.
const GROUPS = /[ \u00a0\u202f]/g;
const CURRENCY = /(?:kr|sek|:-)\.?$/i;
const NUMBER = /^(\d+)(?:[,.](\d{1,2}))?$/;

/** Öre from "990", "990,50", "1 990 kr"; null for anything else (negatives, letters, "990.50.1"). */
export function parseSwedishAmount(value: string): number | null {
  const text = value.trim().replace(CURRENCY, '').trim().replace(GROUPS, '');
  const match = NUMBER.exec(text);
  if (!text || !match) return null;
  const whole = Number(match[1]);
  const fraction = Number((match[2] ?? '').padEnd(2, '0') || '0');
  return whole * 100 + fraction;
}

/** The yearly value for sums: monthly × 12, yearly and one-time × 1. */
export function annualizedAmount(minor: number | null, interval: AmountInterval): number | null {
  if (minor === null) return null;
  return interval === 'monthly' ? minor * 12 : minor;
}

const formatters = new Map<string, Intl.NumberFormat>();

function formatter(currency: string, decimals: boolean): Intl.NumberFormat {
  const locale = intlLocale();
  const key = `${locale}:${currency}:${decimals ? 2 : 0}`;
  let cached = formatters.get(key);
  if (!cached) {
    cached = new Intl.NumberFormat(locale, {
      style: 'currency',
      currency,
      minimumFractionDigits: decimals ? 2 : 0,
      maximumFractionDigits: decimals ? 2 : 0,
    });
    formatters.set(key, cached);
  }
  return cached;
}

/** "12 000 kr", "990 kr/mån", "11 880 kr/år". */
export function formatAmount(
  minor: number,
  currency = 'SEK',
  interval: AmountInterval = 'one_time',
): string {
  const amount = formatter(currency, minor % 100 !== 0).format(minor / 100);
  if (interval === 'monthly') return i18n.t('deals.perMonth', { amount });
  if (interval === 'yearly') return i18n.t('deals.perYear', { amount });
  return amount;
}

/** The amount as the user edits it: "1 990" or "990,50". */
export function amountInput(minor: number | null): string {
  if (minor === null) return '';
  return new Intl.NumberFormat('sv-SE', {
    minimumFractionDigits: minor % 100 ? 2 : 0,
    maximumFractionDigits: 2,
    useGrouping: true,
  })
    .format(minor / 100)
    .replace(/[\u00a0\u202f]/g, ' ');
}
