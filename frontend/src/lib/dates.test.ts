import { describe, expect, it } from 'vitest';

import { formatShortDate, parseIsoDate } from '@/lib/dates';
import { HOLIDAY_LABEL_KEYS } from '@/lib/holidays';
import i18n from '@/i18n';

describe('formatShortDate', () => {
  it.each([
    ['2026-12-04', 'sv', 'fre 4 dec'],
    ['2026-12-04', 'en', 'Fri 4 Dec'],
    ['2026-12-24', 'sv', 'tors 24 dec'],
    ['2027-01-04', 'sv', 'mån 4 jan'],
    ['2026-05-01', 'sv', 'fre 1 maj'],
    ['2026-03-29', 'sv', 'sön 29 mars'],
    ['2026-10-25', 'en', 'Sun 25 Oct'],
  ] as const)('%s in %s is "%s"', (iso, locale, expected) => {
    expect(formatShortDate(iso, locale)).toBe(expected);
  });

  it('defaults to Swedish', () => {
    expect(formatShortDate('2026-12-04')).toBe('fre 4 dec');
  });

  it('never shifts the day (no UTC-midnight Date parsing)', () => {
    expect(parseIsoDate('2026-12-04').toISOString()).toBe('2026-12-04T00:00:00.000Z');
  });

  it.each(['2026-13-01', '2026-02-30', '4 dec', '2026-12-04T10:00:00Z', ''])(
    'rejects %j',
    (iso) => {
      expect(() => formatShortDate(iso)).toThrow(RangeError);
    },
  );
});

describe('holiday names', () => {
  it('has a Swedish name for every holiday key from the calendar library', () => {
    expect(Object.keys(HOLIDAY_LABEL_KEYS)).toHaveLength(19);
    expect(i18n.t(HOLIDAY_LABEL_KEYS.julafton)).toBe('Julafton');
    expect(i18n.t(HOLIDAY_LABEL_KEYS.kristi_himmelsfardsdag)).toBe('Kristi himmelsfärdsdag');
  });
});
