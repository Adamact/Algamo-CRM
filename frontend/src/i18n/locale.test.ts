import { afterEach, describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { intlLocale } from '@/i18n/locale';
import { formatDate, formatDateTime, formatRelative } from '@/lib/format';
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
});
