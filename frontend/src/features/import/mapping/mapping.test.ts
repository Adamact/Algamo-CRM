// @vitest-environment node
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import type { ImportEntity, ImportShape, ImportTargetField, ImportTargets } from '@/api/imports';
import { readSheetBytes } from '@/features/import/parse/parse';

import {
  autoMap,
  type ColumnTarget,
  IGNORE,
  mappingProblems,
  NOTE,
  SHAPE_ENTITIES,
  targetId,
} from './autoMap';
import { FOLD_TABLE, headerCore, normalizeHeader } from './fold';
import { SNIFF_SHARE, sniffColumn } from './sniff';
import { matchOption, matchOwner, suggestOption } from './valueMatch';

const FIXTURES = resolve(process.cwd(), '../tests/fixtures/import') + '/';

/** The server's standard targets (crm.imports.targets.STANDARD). */
const STANDARD: Record<ImportEntity, [string, ImportTargetField['type']][]> = {
  company: [
    ['name', 'text'],
    ['org_number', 'org_number'],
    ['website_url', 'url'],
    ['phone', 'phone'],
    ['address_line1', 'text'],
    ['postal_code', 'text'],
    ['city', 'text'],
    ['country', 'text'],
    ['address', 'text'],
    ['industry', 'select'],
    ['lead_source', 'select'],
    ['linkedin_url', 'url'],
    ['owner', 'owner'],
    ['description', 'longtext'],
  ],
  contact: [
    ['first_name', 'text'],
    ['last_name', 'text'],
    ['full_name', 'text'],
    ['email', 'email'],
    ['extra_email', 'email'],
    ['phone', 'phone'],
    ['mobile_phone', 'phone'],
    ['job_title', 'text'],
    ['linkedin_url', 'url'],
    ['company_name', 'text'],
    ['owner', 'owner'],
    ['description', 'longtext'],
  ],
  deal: [
    ['name', 'text'],
    ['stage_id', 'select'],
    ['amount', 'amount'],
    ['currency', 'text'],
    ['expected_close_date', 'date'],
    ['owner', 'owner'],
    ['description', 'longtext'],
  ],
};

function targetsFor(shape: ImportShape, custom: ImportTargetField[] = []): ImportTargets {
  return {
    shape,
    entities: SHAPE_ENTITIES[shape].map((entity, index) => ({
      entity,
      fields: [
        ...STANDARD[entity]
          .filter(([name]) => name !== 'company_name' || shape === 'contacts')
          .map(([name, type]) => ({ field: name, type, custom: false })),
        ...(index === 0 ? custom : []),
      ],
    })),
    members: [],
  };
}

function sheet(name: string, sheetName?: string) {
  const bytes = new Uint8Array(readFileSync(FIXTURES + name));
  return readSheetBytes(name, bytes, sheetName ? { sheetName } : {});
}

function mapSheet(name: string, shape: ImportShape, sheetName?: string) {
  const data = sheet(name, sheetName);
  const columns = data.headers.map((_, index) => data.rows.map((row) => row[index]?.text ?? ''));
  const mapping = autoMap({ headers: data.headers, columns, shape, targets: targetsFor(shape) });
  return Object.fromEntries(
    data.headers.map((header, index) => [header, targetId(mapping[index] ?? IGNORE)]),
  );
}

describe('fold', () => {
  it('folds å, ä, ö and é with the explicit table, not Swedish collation', () => {
    expect(normalizeHeader('Förnamn')).toBe(normalizeHeader('Fornamn'));
    expect(normalizeHeader('Företag')).toBe('foretag');
    expect(normalizeHeader('Ämne Åtgärd')).toBe('amne atgard');
    expect(normalizeHeader('Café')).toBe('cafe');
    expect(normalizeHeader('  E-mail 1 - Value ')).toBe('e mail 1 value');
    expect(normalizeHeader('Org.nr')).toBe('org nr');
    // NFD input (macOS) folds the same as NFC.
    expect(normalizeHeader('Förnamn')).toBe('fornamn');
    expect(headerCore('Telefon (arbete)')).toBe('telefon');
    expect(FOLD_TABLE).toMatchObject({ å: 'a', ä: 'a', ö: 'o', é: 'e' });
    expect(
      readFileSync(resolve(process.cwd(), 'src/features/import/mapping/fold.ts'), 'utf8'),
    ).not.toMatch(/new Intl\.Collator/);
  });
});

describe('autoMap', () => {
  it('maps the Outlook export with no manual change', () => {
    const mapped = mapSheet('outlook_kontakter_export.csv', 'contacts_with_company');
    expect(mapped).toMatchObject({
      Förnamn: 'contact.first_name',
      Efternamn: 'contact.last_name',
      'E-postadress': 'contact.email',
      'Telefon (arbete)': 'contact.phone',
      Mobiltelefon: 'contact.mobile_phone',
      Företag: 'company.name',
      // "Befattning" is the job title; Outlook's "Titel" is a courtesy title, left out.
      Befattning: 'contact.job_title',
      Titel: 'ignore',
      'Gatuadress (arbete)': 'company.address_line1',
      'Postort (arbete)': 'company.city',
      'Postnummer (arbete)': 'company.postal_code',
      Anteckningar: 'note',
      'E-posttyp': 'ignore',
      'Visningsnamn för e-post': 'ignore',
    });
    expect(mapSheet('outlook_kontakter_export.csv', 'contacts')).toMatchObject({
      Företag: 'contact.company_name',
    });
  });

  it('maps the Google Contacts export with no manual change', () => {
    const mapped = mapSheet('google_contacts_export.csv', 'contacts_with_company');
    expect(mapped).toMatchObject({
      'First Name': 'contact.first_name',
      'Last Name': 'contact.last_name',
      'E-mail 1 - Value': 'contact.email',
      'Phone 1 - Value': 'contact.phone',
      'Organization Name': 'company.name',
      'Organization Title': 'contact.job_title',
    });
  });

  it('covers every header of the Outlook and Google fixtures', () => {
    // Headers deliberately left to "Ignorera": nothing in the CRM holds them.
    const unmapped = new Set([
      'Mellannamn',
      'Avdelning',
      'E-posttyp',
      'Visningsnamn för e-post',
      'Middle Name',
      'Phonetic First Name',
      'Phonetic Middle Name',
      'Phonetic Last Name',
      'Name Prefix',
      'Name Suffix',
      'Nickname',
      'File As',
      'Organization Department',
      'Birthday',
      'Photo',
      'Labels',
      'E-mail 1 - Label',
      'Phone 1 - Label',
    ]);
    for (const name of ['outlook_kontakter_export.csv', 'google_contacts_export.csv']) {
      const data = sheet(name);
      // Every column filled, so only the dictionary decides.
      const columns = data.headers.map(() => ['x']);
      const mapping = autoMap({
        headers: data.headers,
        columns,
        shape: 'contacts_with_company',
        targets: targetsFor('contacts_with_company'),
      });
      data.headers.forEach((header, index) => {
        const expected = unmapped.has(header) || header === 'Titel' ? 'ignore' : 'mapped';
        expect([header, mapping[index]?.kind === 'ignore' ? 'ignore' : 'mapped']).toEqual([
          header,
          expected,
        ]);
      });
    }
  });

  it('maps the sponsor sheet and the contacts sheet of the partner workbook', () => {
    const sponsors = mapSheet('sponsorer_partnerorg.xlsx', 'contacts_with_company');
    expect(sponsors).toMatchObject({
      Företag: 'company.name',
      'E-post': 'contact.email',
      'Org.nr (12 siffror)': 'company.org_number',
      Postnummer: 'company.postal_code',
      Ort: 'company.city',
      Namn: 'contact.full_name',
      Telefon: 'contact.phone',
    });
    const contacts = mapSheet('sponsorer_partnerorg.xlsx', 'contacts_with_company', 'Kontakter');
    expect(contacts).toEqual({
      Förnamn: 'contact.first_name',
      Efternamn: 'contact.last_name',
      Företag: 'company.name',
      'E-post': 'contact.email',
      Mobil: 'contact.mobile_phone',
    });
  });

  it('maps ASCII-only headers like their Swedish forms', () => {
    const headers = ['Fornamn', 'Efternamn', 'Foretag', 'E-postadress', 'Befattning', 'Kalla'];
    const mapping = autoMap({
      headers,
      columns: headers.map(() => ['x']),
      shape: 'contacts_with_company',
      targets: targetsFor('contacts_with_company'),
    });
    expect(mapping.map(targetId)).toEqual([
      'contact.first_name',
      'contact.last_name',
      'company.name',
      'contact.email',
      'contact.job_title',
      'company.lead_source',
    ]);
  });

  it('uses the primary entity for "Namn", custom field labels, and values when the header says nothing', () => {
    const custom: ImportTargetField = {
      field: 'cf_niva',
      type: 'select',
      custom: true,
      label: 'Nivå',
    };
    const headers = ['Namn', 'Nivå', 'Kolumn 3', 'Kolumn 4', 'Tom'];
    const columns = [
      ['Exempel AB'],
      ['Guld'],
      ['a@example.com', 'b@example.org', 'c@example.net', 'd@example.com', 'e@example.com'],
      ['https://www.linkedin.com/company/exempel'],
      ['', ' '],
    ];
    const mapping = autoMap({
      headers,
      columns,
      shape: 'companies',
      targets: targetsFor('companies', [custom]),
    });
    expect(mapping.map(targetId)).toEqual([
      'company.name',
      'company.cf_niva',
      // A companies list has no e-mail target: the column stays out.
      'ignore',
      'company.linkedin_url',
      'ignore',
    ]);
    const deal = autoMap({
      headers: ['Namn'],
      columns: [['Årsavtal']],
      shape: 'deals_with_company_contact',
      targets: targetsFor('deals_with_company_contact'),
    });
    expect(deal.map(targetId)).toEqual(['deal.name']);
  });
});

describe('sniffColumn', () => {
  it('recognises emails, org.nr, URLs, LinkedIn URLs and phones', () => {
    expect(sniffColumn(['a@example.com', 'b@example.org', ''])).toBe('email');
    expect(sniffColumn(['432101-2348', '4555024688'])).toBe('org_number');
    expect(
      sniffColumn(['https://exempel.example', 'www.foretag.example', 'butik.example.com']),
    ).toBe('url');
    expect(sniffColumn(['https://www.linkedin.com/in/exempel', 'linkedin.com/in/test'])).toBe(
      'linkedin',
    );
    expect(sniffColumn(['070-174 06 05', '+46 31 390 06 23', '070-174 06 42'])).toBe('phone');
    expect(sniffColumn(['Guld', 'Silver'])).toBeNull();
    expect(sniffColumn(['12 500', '30 000'])).toBeNull();
    expect(sniffColumn([])).toBeNull();
  });

  it(`does not sniff a column below ${SNIFF_SHARE * 100} %`, () => {
    const values = [
      'a@example.com',
      'b@example.com',
      'c@example.com',
      'd@example.com',
      'okänd',
      'saknas',
    ];
    expect(sniffColumn(values)).toBeNull();
    expect(sniffColumn(values.slice(0, 5))).toBe('email');
  });
});

describe('mappingProblems', () => {
  const field = (entity: ImportEntity, name: string): ColumnTarget => ({
    kind: 'field',
    entity,
    field: name,
  });

  it('needs the required fields of the shape', () => {
    expect(mappingProblems([field('company', 'city')], 'companies')).toEqual([
      { code: 'required', shape: 'companies' },
    ]);
    expect(mappingProblems([field('contact', 'email')], 'contacts')).toEqual([]);
    expect(mappingProblems([field('company', 'name')], 'contacts_with_company')).toHaveLength(1);
    expect(
      mappingProblems(
        [field('company', 'name'), field('deal', 'stage_id')],
        'deals_with_company_contact',
      ),
    ).toEqual([]);
    expect(mappingProblems([field('deal', 'amount')], 'deals_with_company_contact')).toHaveLength(
      1,
    );
  });

  it('refuses a target mapped twice, except notes and extra emails', () => {
    const mapping = [
      field('company', 'name'),
      field('company', 'name'),
      NOTE,
      NOTE,
      field('contact', 'extra_email'),
      field('contact', 'extra_email'),
      IGNORE,
      IGNORE,
    ];
    expect(mappingProblems(mapping, 'companies')).toEqual([
      { code: 'duplicate', target: 'company.name', columns: [0, 1] },
    ]);
  });
});

describe('value and owner matching', () => {
  const stages = [
    { value: 's1', label: 'Ny' },
    { value: 's2', label: 'Offert skickad' },
  ];
  const sources = [
    { value: 'google', label: 'Google-sökning' },
    { value: 'ai', label: 'ChatGPT eller annan AI-assistent' },
    { value: 'fortnox', label: 'Fortnox marknadsplats' },
    { value: 'linkedin', label: 'LinkedIn' },
    { value: 'tips', label: 'Tips från någon' },
    { value: 'annat', label: 'Annat' },
  ];

  it('maps "offert skickat" to Offert skickad and the lead-source variants to their options', () => {
    expect(matchOption('offert skickat', stages, 'deal.stage_id')).toBe('s2');
    expect(matchOption('Offert', stages, 'deal.stage_id')).toBe('s2');
    expect(matchOption('NY', stages, 'deal.stage_id')).toBe('s1');
    expect(matchOption('Google', sources, 'company.lead_source')).toBe('google');
    expect(matchOption('ChatGPT', sources, 'company.lead_source')).toBe('ai');
    expect(matchOption('Fortnox', sources, 'company.lead_source')).toBe('fortnox');
    expect(matchOption('linkedin', sources, 'company.lead_source')).toBe('linkedin');
    expect(matchOption('Tips', sources, 'company.lead_source')).toBe('tips');
    expect(matchOption('Mässa', sources, 'company.lead_source')).toBeNull();
    expect(suggestOption('Mässa', sources, 'company.lead_source')).toBe('annat');
    expect(suggestOption('Okänt', stages, 'deal.stage_id')).toBeNull();
  });

  it('finds active members by email, full name and a unique first name', () => {
    const members = [
      { user_id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com' },
      { user_id: 'u2', name: 'Erik Lund', email: 'erik@example.com' },
      { user_id: 'u3', name: 'Erik Öberg', email: 'erik.o@example.com' },
    ];
    expect(matchOwner('ANNA.BERG@example.com', members)).toBe('u1');
    expect(matchOwner('anna berg', members)).toBe('u1');
    expect(matchOwner('Anna', members)).toBe('u1');
    expect(matchOwner('Erik Oberg', members)).toBe('u3');
    // Two members are called Erik: no guess.
    expect(matchOwner('Erik', members)).toBeNull();
    expect(matchOwner('Lena (slutat)', members)).toBeNull();
  });
});
