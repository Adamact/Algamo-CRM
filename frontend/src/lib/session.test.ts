import { describe, expect, it } from 'vitest';

import { loginPath, safeReturnTo } from '@/lib/session';

describe('loginPath', () => {
  it('carries the page to return to', () => {
    expect(loginPath('/companies')).toBe('/login?return_to=%2Fcompanies');
    expect(loginPath('/deals?stage=2#x')).toBe('/login?return_to=%2Fdeals%3Fstage%3D2%23x');
  });

  it('leaves out the start page', () => {
    expect(loginPath('/')).toBe('/login');
  });
});

describe('safeReturnTo', () => {
  it.each(['/companies', '/deals?stage=2', '/people/1#notes'])('keeps %s', (path) => {
    expect(safeReturnTo(path)).toBe(path);
  });

  it.each([
    null,
    '',
    'companies',
    '//evil.example',
    '/\\evil.example',
    '/\t/evil.example',
    'https://evil.example/',
    'javascript:alert(1)',
    '/login',
    '/login?return_to=%2F',
  ])('replaces %s with the start page', (value) => {
    expect(safeReturnTo(value)).toBe('/');
  });
});
