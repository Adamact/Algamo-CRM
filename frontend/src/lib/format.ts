import i18n from '@/i18n';

/** Swedish formatting. All helpers use locale sv-SE and the Europe/Stockholm time zone. */
export const LOCALE = 'sv-SE';
export const TIME_ZONE = 'Europe/Stockholm';

const DAY_MS = 86_400_000;
const DECIMAL_RE = /^[+-]?\d+(\.\d+)?$/;

const moneyFormatters = new Map<string, Intl.NumberFormat>();

function moneyFormatter(currency: string): Intl.NumberFormat {
  let formatter = moneyFormatters.get(currency);
  if (!formatter) {
    formatter = new Intl.NumberFormat(LOCALE, {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
      trailingZeroDisplay: 'stripIfInteger',
    });
    moneyFormatters.set(currency, formatter);
  }
  return formatter;
}

/**
 * `990 kr`, `1 234,50 kr` (U+00A0 as separators). Decimal strings from the API
 * (e.g. `"1234.50"`) are formatted exactly, without a round trip through a float.
 */
export function formatMoney(amount: string | number, currency = 'SEK'): string {
  if (typeof amount === 'string') {
    const trimmed = amount.trim();
    if (!DECIMAL_RE.test(trimmed)) {
      throw new RangeError('formatMoney: amount is not a decimal string');
    }
    return moneyFormatter(currency).format(trimmed as Intl.StringNumericLiteral);
  }
  return moneyFormatter(currency).format(amount);
}

const countFormatter = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 });

/** `1 234` */
export function formatCount(n: number): string {
  return countFormatter.format(n);
}

const dateFormatter = new Intl.DateTimeFormat(LOCALE, {
  timeZone: TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const dateTimeFormatter = new Intl.DateTimeFormat(LOCALE, {
  timeZone: TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

type DateInput = Date | string | number;

function toDate(value: DateInput): Date {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) {
    throw new RangeError('Invalid date');
  }
  return date;
}

/** `2026-11-30` (calendar date in Stockholm) */
export function formatDate(value: DateInput): string {
  return dateFormatter.format(toDate(value));
}

/** `2026-11-30 14:05` (Stockholm time) */
export function formatDateTime(value: DateInput): string {
  return dateTimeFormatter.format(toDate(value));
}

/** Days since the epoch of the Stockholm calendar date of `date` (DST-safe). */
function stockholmDayNumber(date: Date): number {
  const [year, month, day] = formatDate(date).split('-').map(Number);
  return Date.UTC(year ?? 0, (month ?? 1) - 1, day ?? 1) / DAY_MS;
}

const relativeFormatter = new Intl.RelativeTimeFormat(LOCALE, { numeric: 'always' });

/**
 * Relative calendar distance in Stockholm: `idag`, `igår`, `imorgon`,
 * `för 3 dagar sedan`, `om 2 dagar`, then months and years.
 */
export function formatRelative(value: DateInput, now: Date = new Date()): string {
  const days = stockholmDayNumber(toDate(value)) - stockholmDayNumber(now);

  if (days === 0) return i18n.t('common.today');
  if (days === -1) return i18n.t('common.yesterday');
  if (days === 1) return i18n.t('common.tomorrow');

  const abs = Math.abs(days);
  if (abs < 30) return relativeFormatter.format(days, 'day');
  if (abs < 365) return relativeFormatter.format(Math.round(days / 30.44), 'month');
  return relativeFormatter.format(Math.round(days / 365.25), 'year');
}
