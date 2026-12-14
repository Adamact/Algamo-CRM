import { afterEach, describe, expect, it } from 'vitest';

import { relativeTime } from '@/components/timeline/TimelineItem';
import { entityList } from '@/features/import/history/historyLabels';
import i18n from '@/i18n';
import { intlLocale } from '@/i18n/locale';
import {
  formatDate,
  formatDateTime,
  formatList,
  formatRelative,
  formatRelativeUnit,
  isoDate,
} from '@/lib/format';
import { formatAmount } from '@/lib/money';

describe('the English locale (#134)', () => {
  afterEach(async () => {
    await i18n.changeLanguage('sv');
  });

  it('is Swedish by default', () => {
    expect(i18n.language).toBe('sv');
    expect(intlLocale()).toBe('sv-SE');
    expect(i18n.t('nav.companies')).toBe('Företag');
    expect(formatDate('2026-11-30T12:00:00Z')).toBe('2026-11-30');
  });

  it('translates with the glossary terms and formats en-GB', async () => {
    await i18n.changeLanguage('en');
    expect(intlLocale()).toBe('en-GB');
    expect(document.documentElement.lang).toBe('en');
    expect(i18n.t('nav.companies')).toBe('Companies');
    expect(i18n.t('nav.people')).toBe('Contacts');
    expect(i18n.t('nav.trash')).toBe('Trash');
    expect(i18n.t('common.companyCount', { count: 2 })).toBe('2 companies');
    expect(formatDate('2026-11-30T12:00:00Z')).toBe('30 Nov 2026');
    expect(formatDateTime('2026-11-30T13:05:00Z')).toBe('30 Nov 2026, 14:05');
    expect(formatRelative('2026-11-27T12:00:00Z', new Date('2026-11-30T12:00:00Z'))).toBe(
      '3 days ago',
    );
    expect(formatAmount(1_250_000, 'SEK')).toMatch(/^SEK\s12,500$/);
  });

  it('formats again when the language changes back', async () => {
    await i18n.changeLanguage('en');
    expect(formatDate('2026-11-30T12:00:00Z')).toBe('30 Nov 2026');
    await i18n.changeLanguage('sv');
    expect(formatDate('2026-11-30T12:00:00Z')).toBe('2026-11-30');
    expect(formatRelative('2026-11-27T12:00:00Z', new Date('2026-11-30T12:00:00Z'))).toBe(
      'för 3 dagar sedan',
    );
  });

  it('keeps isoDate as YYYY-MM-DD in Stockholm whatever the language (#395)', async () => {
    expect(isoDate('2026-11-30T12:00:00Z')).toBe('2026-11-30');
    await i18n.changeLanguage('en');
    expect(isoDate('2026-11-30T12:00:00Z')).toBe('2026-11-30');
    // 23:30 UTC on 8 Dec is already 9 Dec in Stockholm.
    expect(isoDate('2026-12-08T23:30:00Z')).toBe('2026-12-09');
    expect(isoDate()).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it('formats relative units and lists in the UI language (#395)', async () => {
    expect(formatRelativeUnit(-3, 'hour')).toBe('för 3 timmar sedan');
    expect(formatRelativeUnit(-1, 'day')).toBe('i går');
    expect(formatList(['namn', 'telefon', 'e-post'])).toBe('namn, telefon och e-post');
    await i18n.changeLanguage('en');
    expect(formatRelativeUnit(-3, 'hour')).toBe('3 hours ago');
    expect(formatRelativeUnit(-1, 'day')).toBe('yesterday');
    expect(formatList(['name', 'phone', 'email'])).toBe('name, phone and email');
  });

  it('writes timeline times and import lists in English, not Swedish (#395)', async () => {
    const now = new Date('2026-11-30T12:00:00Z');
    expect(relativeTime('2026-11-30T09:00:00Z', now)).toBe('för 3 timmar sedan');
    expect(entityList({ company: 120, contact: 210 }, i18n.t)).toBe(
      '120 kunder och 210 kontaktpersoner',
    );
    await i18n.changeLanguage('en');
    expect(relativeTime('2026-11-30T09:00:00Z', now)).toBe('3 hours ago');
    expect(entityList({ company: 120, contact: 210 }, i18n.t)).toBe(
      '120 companies and 210 contacts',
    );
  });
});
