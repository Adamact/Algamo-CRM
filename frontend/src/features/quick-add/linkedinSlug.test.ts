import { describe, expect, it } from 'vitest';

import { nameFromSlug, normalizeLinkedIn, splitName } from './linkedinSlug';

describe('normalizeLinkedIn', () => {
  it.each([
    [
      'https://www.linkedin.com/in/anna-berg-1a2b3c/',
      'https://www.linkedin.com/in/anna-berg-1a2b3c',
    ],
    ['se.linkedin.com/in/anna-berg?trk=public', 'https://www.linkedin.com/in/anna-berg'],
    ['https://m.linkedin.com/in/anna-berg#x', 'https://www.linkedin.com/in/anna-berg'],
    [
      'linkedin.com/company/exempel-grossisten/about',
      'https://www.linkedin.com/company/exempel-grossisten',
    ],
  ])('%s', (input, url) => {
    expect(normalizeLinkedIn(input)?.url).toBe(url);
  });

  it('tells profiles from companies and rejects other links', () => {
    expect(normalizeLinkedIn('linkedin.com/in/anna')?.kind).toBe('person');
    expect(normalizeLinkedIn('linkedin.com/company/x')?.kind).toBe('company');
    expect(normalizeLinkedIn('https://example.test/in/anna')).toBeNull();
    expect(normalizeLinkedIn('https://www.linkedin.com/feed/')).toBeNull();
    expect(normalizeLinkedIn('')).toBeNull();
  });
});

describe('nameFromSlug', () => {
  it.each([
    ['anna-%C3%B6berg-1a2b3c', 'Anna Öberg'],
    ['%C3%A5sa-%C3%A4lvstr%C3%B6m', 'Åsa Älvström'],
    ['per-holm-12345678', 'Per Holm'],
    ['ANNA-BERG', 'Anna Berg'],
    ['bjorn', 'Bjorn'],
  ])('%s -> %s', (slug, name) => {
    expect(nameFromSlug(slug)).toBe(name);
  });

  it('splits the suggestion into first and last name', () => {
    expect(splitName('Anna Maria Öberg')).toEqual({ first: 'Anna Maria', last: 'Öberg' });
    expect(splitName('Anna')).toEqual({ first: 'Anna', last: '' });
  });
});
