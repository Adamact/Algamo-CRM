import { describe, expect, it } from 'vitest';

import { checkCatalog, compareCatalogs, parseIgnoreFile } from './check-i18n.ts';

const encode = (text: string) => new TextEncoder().encode(text);

function check(catalog: string | Uint8Array, sources: string[] = [], ignored: string[] = []) {
  return checkCatalog({
    catalog: typeof catalog === 'string' ? encode(catalog) : catalog,
    sources,
    ignored: new Set(ignored),
  });
}

describe('checkCatalog', () => {
  it('passes a catalog whose keys are all used', () => {
    const result = check('{"nav":{"companies":"Företag"}}', ["t('nav.companies')"]);
    expect(result).toEqual({ errors: [], warnings: [] });
  });

  it('fails on an empty value', () => {
    const result = check('{"nav":{"companies":" "}}', ["t('nav.companies')"]);
    expect(result.errors).toEqual(['nav.companies: empty value']);
  });

  it('fails on non-string values', () => {
    const result = check('{"nav":{"count":3}}', ["t('nav.count')"]);
    expect(result.errors).toEqual(['nav.count: value must be a string']);
  });

  it('fails on unused keys unless they are ignored', () => {
    expect(check('{"a":{"b":"x"}}').errors).toEqual(['a.b: unused in the source']);

    const ignored = check('{"a":{"b":"x"}}', [], ['a.b']);
    expect(ignored.errors).toEqual([]);
    expect(ignored.warnings).toEqual(['a.b: unused (ignored)']);
  });

  it('treats plural keys as their base key', () => {
    const catalog = '{"common":{"companyCount_one":"{{count}} företag","companyCount_other":"x"}}';
    expect(check(catalog, ["t('common.companyCount', { count })"]).errors).toEqual([]);
  });

  it('warns about stale ignore entries', () => {
    const result = check('{"a":{"b":"x"}}', ["t('a.b')"], ['a.b', 'gone.key']);
    expect(result.warnings).toEqual([
      'a.b: used in the source, remove it from the ignore file',
      'gone.key: in the ignore file but not in the catalog',
    ]);
  });

  it('fails on a BOM', () => {
    const bytes = new Uint8Array([0xef, 0xbb, 0xbf, ...encode('{"a":{"b":"x"}}')]);
    expect(check(bytes, ["t('a.b')"]).errors).toEqual(['catalog starts with a UTF-8 BOM']);
  });

  it('fails on invalid UTF-8', () => {
    // Latin-1 "ö" (0xf6) is not valid UTF-8.
    const bytes = new Uint8Array([...encode('{"a":"F'), 0xf6, ...encode('retag"}')]);
    expect(check(bytes).errors).toEqual(['catalog is not valid UTF-8']);
  });
});

describe('compareCatalogs (#134)', () => {
  const sv = {
    nav: { companies: 'Företag' },
    common: { count_one: '{{count}} företag', count_other: '{{count}} företag' },
    legal: { link: 'Läs <1>villkoren</1> för {{ name, upper }}' },
  };

  it('passes a translation with the same keys and placeholders', () => {
    const en = {
      nav: { companies: 'Companies' },
      common: { count_one: '{{count}} company', count_other: '{{count}} companies' },
      legal: { link: 'Read the <1>terms</1> for {{name, upper}}' },
    };
    expect(compareCatalogs(sv, en)).toEqual([]);
  });

  it('fails on missing, extra and empty keys', () => {
    const en = {
      nav: { companies: ' ', people: 'Contacts' },
      common: { count_one: '{{count}} company', count_other: '{{count}} companies' },
    };
    expect(compareCatalogs(sv, en)).toEqual([
      'nav.companies: empty value',
      'legal.link: missing',
      'nav.people: not in the Swedish catalog',
    ]);
  });

  it('fails when a placeholder or tag is lost or renamed', () => {
    const en = {
      nav: { companies: 'Companies' },
      common: { count_one: '{{n}} company', count_other: '{{count}} companies' },
      legal: { link: 'Read the terms for {{name}}' },
    };
    expect(compareCatalogs(sv, en)).toEqual([
      'common.count_one: expected {{count}}, got {{n}}',
      'legal.link: expected </1> <1> {{name}}, got {{name}}',
    ]);
  });
});

describe('parseIgnoreFile', () => {
  it('skips comments and blank lines', () => {
    expect([...parseIgnoreFile('# header\n\nnav.deals  # used by #9\r\nauth.signIn\n')]).toEqual([
      'nav.deals',
      'auth.signIn',
    ]);
  });
});
