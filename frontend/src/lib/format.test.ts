import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { formatCount, formatDate, formatDateTime, formatMoney, formatRelative } from '@/lib/format';

const NBSP = String.fromCharCode(0xa0);

describe('formatMoney', () => {
  it('formats whole amounts without decimals', () => {
    expect(formatMoney(990)).toBe(`990${NBSP}kr`);
  });

  it('formats decimal strings with two decimals and U+00A0 separators', () => {
    expect(formatMoney('1234.5')).toBe(`1${NBSP}234,50${NBSP}kr`);
    expect(formatMoney('1234.50')).toBe(`1${NBSP}234,50${NBSP}kr`);
    expect(formatMoney('990.00')).toBe(`990${NBSP}kr`);
  });

  it('formats large decimal strings exactly', () => {
    expect(formatMoney('123456789012.35')).toBe(`123${NBSP}456${NBSP}789${NBSP}012,35${NBSP}kr`);
  });

  it('rejects non-decimal strings', () => {
    expect(() => formatMoney('12,50')).toThrow(RangeError);
    expect(() => formatMoney('abc')).toThrow(RangeError);
  });
});

describe('formatCount', () => {
  it('groups thousands with U+00A0', () => {
    expect(formatCount(1234)).toBe(`1${NBSP}234`);
  });
});

describe('dates', () => {
  it('formats an ISO calendar date in Stockholm', () => {
    expect(formatDate(new Date('2026-11-30T12:00:00Z'))).toBe('2026-11-30');
    // 23:30 UTC on the 30th is already Dec 1 in Stockholm.
    expect(formatDate('2026-11-30T23:30:00Z')).toBe('2026-12-01');
  });

  it('formats date and time in 24h Stockholm time', () => {
    expect(formatDateTime(new Date('2026-11-30T13:05:00Z'))).toBe('2026-11-30 14:05');
    expect(formatDateTime('2026-07-01T13:05:00Z')).toBe('2026-07-01 15:05');
  });
});

describe('formatRelative', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-11-30T10:00:00+01:00'));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('runs with TZ=Europe/Stockholm', () => {
    expect(Intl.DateTimeFormat().resolvedOptions().timeZone).toBe('Europe/Stockholm');
  });

  it('says idag, igår and imorgon', () => {
    expect(formatRelative(new Date('2026-11-30T23:00:00+01:00'))).toBe('idag');
    expect(formatRelative(new Date('2026-11-29T08:00:00+01:00'))).toBe('igår');
    expect(formatRelative(new Date('2026-12-01T00:30:00+01:00'))).toBe('imorgon');
  });

  it('gives för 3 dagar sedan and om 2 dagar', () => {
    expect(formatRelative(new Date('2026-11-27T10:00:00+01:00'))).toBe('för 3 dagar sedan');
    expect(formatRelative(new Date('2026-12-02T10:00:00+01:00'))).toBe('om 2 dagar');
  });

  it('counts calendar days across the October DST change', () => {
    vi.setSystemTime(new Date('2026-10-26T00:30:00+01:00'));
    // Sunday 25 October 2026 is the change from CEST to CET.
    expect(formatRelative(new Date('2026-10-23T23:30:00+02:00'))).toBe('för 3 dagar sedan');
  });

  it('switches to months and years for long distances', () => {
    expect(formatRelative(new Date('2026-09-30T10:00:00+02:00'))).toBe('för 2 månader sedan');
    expect(formatRelative(new Date('2024-11-30T10:00:00+01:00'))).toBe('för 2 år sedan');
  });
});
