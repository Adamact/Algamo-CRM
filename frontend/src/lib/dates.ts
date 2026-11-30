/**
 * Civil dates (`YYYY-MM-DD`, no time, no time zone) as the API sends them for due dates
 * and holidays. Never `new Date('YYYY-MM-DD')`: that is UTC midnight and shows the
 * previous day west of Greenwich. The parts are parsed and formatted in UTC instead.
 */

export type DateLocale = 'sv' | 'en';

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const INTL_LOCALE: Record<DateLocale, string> = { sv: 'sv-SE', en: 'en-GB' };
const formatters = new Map<DateLocale, Intl.DateTimeFormat>();

function formatter(locale: DateLocale): Intl.DateTimeFormat {
  let value = formatters.get(locale);
  if (!value) {
    value = new Intl.DateTimeFormat(INTL_LOCALE[locale], {
      weekday: 'short',
      day: 'numeric',
      month: 'short',
      timeZone: 'UTC',
    });
    formatters.set(locale, value);
  }
  return value;
}

/** `'2026-12-04'` → a UTC `Date` for that civil day. Throws on anything else. */
export function parseIsoDate(iso: string): Date {
  const match = ISO_DATE_RE.exec(iso);
  if (!match) throw new RangeError(`not a YYYY-MM-DD date: ${iso}`);
  const [, year, month, day] = match.map(Number) as [number, number, number, number];
  const value = new Date(Date.UTC(year, month - 1, day));
  if (value.getUTCMonth() !== month - 1 || value.getUTCDate() !== day) {
    throw new RangeError(`not a calendar date: ${iso}`);
  }
  return value;
}

/**
 * `formatShortDate('2026-12-04', 'sv')` → `fre 4 dec`; `'en'` → `Fri 4 Dec`. The same
 * format everywhere (follow-up queue, previews, notifications, timeline). sv-SE adds a dot
 * to short months and weekdays ("dec."); it is removed.
 */
export function formatShortDate(iso: string, locale: DateLocale = 'sv'): string {
  const parts = formatter(locale).formatToParts(parseIsoDate(iso));
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    (parts.find((p) => p.type === type)?.value ?? '').replace(/\.$/, '');
  return `${part('weekday')} ${part('day')} ${part('month')}`;
}
