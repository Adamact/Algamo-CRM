import i18n from '@/i18n';
import { intlLocale, perLocale } from '@/i18n/locale';

/**
 * Formatting in the Europe/Stockholm time zone. Shown values follow the UI language
 * (`intlLocale()`, #134): `2026-11-30` in Swedish, `30 Nov 2026` in English. `LOCALE` is
 * for values that must stay Swedish/ISO whatever the language.
 */
export const LOCALE = 'sv-SE';
export const TIME_ZONE = 'Europe/Stockholm';

const DAY_MS = 86_400_000;
const DECIMAL_RE = /^[+-]?\d+(\.\d+)?$/;

const moneyFormatters = new Map<string, Intl.NumberFormat>();

function moneyFormatter(currency: string): Intl.NumberFormat {
  const locale = intlLocale();
  let formatter = moneyFormatters.get(`${locale}:${currency}`);
  if (!formatter) {
    formatter = new Intl.NumberFormat(locale, {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
      trailingZeroDisplay: 'stripIfInteger',
    });
    moneyFormatters.set(`${locale}:${currency}`, formatter);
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

const countFormatter = perLocale((l) => new Intl.NumberFormat(l, { maximumFractionDigits: 0 }));

/** `1 234` */
export function formatCount(n: number): string {
  return countFormatter().format(n);
}

const ISO_DAY: Intl.DateTimeFormatOptions = {
  timeZone: TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
};
// en-GB's numeric 30/11/2026 reads as 11 November to many; spell the month out.
const ENGLISH_DAY: Intl.DateTimeFormatOptions = {
  timeZone: TIME_ZONE,
  year: 'numeric',
  month: 'short',
  day: 'numeric',
};
const isoDateFormatter = new Intl.DateTimeFormat(LOCALE, ISO_DAY);
const dateFormatter = perLocale(
  (l) => new Intl.DateTimeFormat(l, l === LOCALE ? ISO_DAY : ENGLISH_DAY),
);
const dateTimeFormatter = perLocale(
  (l) =>
    new Intl.DateTimeFormat(l, {
      ...(l === LOCALE ? ISO_DAY : ENGLISH_DAY),
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }),
);

type DateInput = Date | string | number;

function toDate(value: DateInput): Date {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) {
    throw new RangeError('Invalid date');
  }
  return date;
}

/**
 * `2026-11-30`, in English `30 Nov 2026` (calendar date in Stockholm). For display only:
 * a value to compare, send or put in a date input is `isoDate` (#395).
 */
export function formatDate(value: DateInput): string {
  return dateFormatter().format(toDate(value));
}

/** The Stockholm calendar date as `2026-11-30` whatever the UI language; today by default. */
export function isoDate(value: DateInput = new Date()): string {
  return isoDateFormatter.format(toDate(value));
}

/** `2026-11-30 14:05`, in English `30 Nov 2026, 14:05` (Stockholm time) */
export function formatDateTime(value: DateInput): string {
  return dateTimeFormatter().format(toDate(value));
}

/** Days since the epoch of the Stockholm calendar date of `date` (DST-safe). */
function stockholmDayNumber(date: Date): number {
  const [year, month, day] = isoDate(date).split('-').map(Number);
  return Date.UTC(year ?? 0, (month ?? 1) - 1, day ?? 1) / DAY_MS;
}

const relativeFormatter = perLocale((l) => new Intl.RelativeTimeFormat(l, { numeric: 'always' }));
const autoRelativeFormatter = perLocale((l) => new Intl.RelativeTimeFormat(l, { numeric: 'auto' }));
const listFormatter = perLocale(
  (l) => new Intl.ListFormat(l, { style: 'long', type: 'conjunction' }),
);

/** `för 3 timmar sedan`, `igår`, `nu`; in English `3 hours ago`, `yesterday`, `now`. */
export function formatRelativeUnit(value: number, unit: Intl.RelativeTimeFormatUnit): string {
  return autoRelativeFormatter().format(value, unit);
}

/** `namn, telefon och e-post`; in English `name, phone and email`. */
export function formatList(items: string[]): string {
  return listFormatter().format(items);
}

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
  if (abs < 30) return relativeFormatter().format(days, 'day');
  if (abs < 365) return relativeFormatter().format(Math.round(days / 30.44), 'month');
  return relativeFormatter().format(Math.round(days / 365.25), 'year');
}
