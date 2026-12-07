// @vitest-environment node
import { describe, expect, it } from 'vitest';

import type { Cell, SheetData } from '@/features/import/parse/types';
import { personnummer, targetsFor } from '@/test/importTargets';

import { IGNORE, NOTE } from './autoMap';
import { inferType, selectOptions } from './inferType';
import {
  buildStagedRows,
  CHUNK_BYTES,
  CHUNK_ROWS,
  chunkRows,
  columnMappingJson,
  initialMapping,
  personalIdColumns,
} from './sourceMapping';

const text = (value: string): Cell => ({ text: value, type: 's' });

function sheet(headers: string[], rows: (string | Cell)[][]): SheetData {
  return {
    headers,
    rows: rows.map((row) => row.map((cell) => (typeof cell === 'string' ? text(cell) : cell))),
    warnings: [],
    headerRowIndex: 0,
    rowNumbers: rows.map((_, index) => index + 2),
  };
}

describe('initialMapping and buildStagedRows', () => {
  const data = sheet(
    ['Affär', 'Steg', 'Ansvarig', 'Belopp', 'Nivå', 'Avslut', 'Hemligt'],
    [
      [
        'Årsavtal',
        'offert skickat',
        'Anna',
        { text: '12 500 kr', raw: 12500, type: 'n' },
        'Guld',
        { text: '2026-03-14', raw: '2026-03-14', type: 'd' },
        'ZZ-IGNORERAD',
      ],
      ['Licens', 'Okänt', 'Lena', '', '', '', 'ZZ-IGNORERAD'],
      ['Tillägg', 'Ny', 'erik.lund@example.com', '', 'Silver', '', ''],
    ],
  );
  const targets = targetsFor('deals_with_company_contact');
  const mapping = initialMapping(data, 'deals_with_company_contact', targets, undefined);

  it('maps the columns, the select values and the owners', () => {
    expect(mapping.columns).toEqual([
      { kind: 'field', entity: 'deal', field: 'name' },
      { kind: 'field', entity: 'deal', field: 'stage_id' },
      { kind: 'field', entity: 'deal', field: 'owner' },
      { kind: 'field', entity: 'deal', field: 'amount' },
      IGNORE,
      { kind: 'field', entity: 'deal', field: 'expected_close_date' },
      IGNORE,
    ]);
    expect(mapping.values[1]).toEqual({
      'offert skickat': { kind: 'option', value: 'stage-offert' },
      Okänt: { kind: 'empty' },
      Ny: { kind: 'option', value: 'stage-ny' },
    });
    expect(mapping.owners).toEqual({
      Anna: { kind: 'member', userId: 'u1' },
      Lena: { kind: 'note' },
      'erik.lund@example.com': { kind: 'member', userId: 'u2' },
    });
  });

  it('stages mapped columns only, with option ids, member ids and the note', () => {
    const noted = { ...mapping, columns: mapping.columns.map((t, i) => (i === 4 ? NOTE : t)) };
    const rows = buildStagedRows(data, noted, targets);
    expect(rows).toEqual([
      {
        row: 2,
        cells: {
          c1: 'Årsavtal',
          c2: 'stage-offert',
          c3: 'u1',
          c4: 12500,
          c6: '2026-03-14',
          note: 'Nivå: Guld',
        },
      },
      { row: 3, cells: { c1: 'Licens', note: 'Tidigare ansvarig: Lena' } },
      { row: 4, cells: { c1: 'Tillägg', c2: 'stage-ny', c3: 'u2', note: 'Nivå: Silver' } },
    ]);
    expect(JSON.stringify(rows)).not.toContain('ZZ-IGNORERAD');
  });

  it('saves a versioned column_mapping that resumes the same choices', () => {
    const changed = {
      ...mapping,
      columns: mapping.columns.map((t, i) => (i === 4 ? NOTE : t)),
      manual: mapping.manual.map((m, i) => i === 4 || m),
    };
    const saved = columnMappingJson(changed, 'deals_with_company_contact');
    expect(saved).toMatchObject({
      version: 1,
      columns: {
        c1: { entity: 'deal', field: 'name', header: 'Affär' },
        c2: { entity: 'deal', field: 'stage_id' },
        note: { entity: 'deal', field: 'import_note' },
      },
      notes: ['c5'],
      values: { c2: { 'offert skickat': 'stage-offert', Okänt: null } },
      owners: { Anna: 'u1', Lena: 'note' },
    });
    expect(saved.columns).not.toHaveProperty('c7');
    const resumed = initialMapping(data, 'deals_with_company_contact', targets, saved);
    expect(resumed.columns).toEqual(changed.columns);
    expect(resumed.manual[4]).toBe(true);
    // Other headers: the saved mapping does not apply.
    const other = sheet(['Namn'], [['Årsavtal']]);
    expect(initialMapping(other, 'deals_with_company_contact', targets, saved).columns).toEqual([
      { kind: 'field', entity: 'deal', field: 'name' },
    ]);
  });
});

describe('personalIdColumns', () => {
  it('flags a mapped column where at least 20 % of the values look like personnummer', () => {
    const ids = [personnummer('19811218-987?'), personnummer('850709-980?')];
    const data = sheet(
      ['Namn', 'Övrigt', 'Ignorerad', 'Få'],
      [
        ['A', ids[0] ?? '', ids[0] ?? '', ids[1] ?? ''],
        ['B', ids[1] ?? '', ids[1] ?? '', 'x'],
        ['C', 'text', '', 'x'],
        ['D', 'text', '', 'x'],
        ['E', '', '', 'x'],
        ['F', '', '', 'x'],
      ],
    );
    const mapping = initialMapping(data, 'contacts', targetsFor('contacts'), undefined);
    const columns = [
      { kind: 'field' as const, entity: 'contact' as const, field: 'full_name' },
      NOTE,
      IGNORE,
      { kind: 'field' as const, entity: 'contact' as const, field: 'job_title' },
    ];
    // "Övrigt": 2 of 4; "Få": 1 of 6 (17 %); "Ignorerad" is never sent.
    expect(personalIdColumns(data, { ...mapping, columns })).toEqual([1]);
  });
});

describe('chunkRows', () => {
  it('splits at 500 rows and at about 850 KB', () => {
    const small = Array.from({ length: 1201 }, (_, index) => ({
      row: index + 2,
      cells: { c1: 'x' },
    }));
    expect(chunkRows(small).map((chunk) => chunk.length)).toEqual([CHUNK_ROWS, CHUNK_ROWS, 201]);
    const big = Array.from({ length: 20 }, (_, index) => ({
      row: index + 2,
      cells: { c1: 'å'.repeat(30_000) },
    }));
    const chunks = chunkRows(big);
    expect(chunks.length).toBeGreaterThan(1);
    for (const chunk of chunks) {
      expect(new TextEncoder().encode(JSON.stringify({ rows: chunk })).byteLength).toBeLessThan(
        CHUNK_BYTES + 1024,
      );
    }
    expect(chunks.flat()).toHaveLength(20);
    expect(chunkRows([])).toEqual([]);
  });
});

describe('inferType', () => {
  const column = (values: (string | Cell)[]) =>
    sheet(
      ['X'],
      values.map((value) => [value]),
    );

  it('suggests Ja/Nej, Datum, Tal, Webbadress, Val or Text from the values', () => {
    expect(inferType(column(['Ja', 'nej', 'JA']), 0)).toBe('boolean');
    expect(
      inferType(column(['2026-03-14', { text: '14/3', raw: '2026-03-14', type: 'd' }]), 0),
    ).toBe('date');
    expect(
      inferType(column(['12 500', '3,5', { text: '1 000 kr', raw: 1000, type: 'n' }]), 0),
    ).toBe('number');
    expect(inferType(column(['https://www.example.com', 'www.example.org']), 0)).toBe('url');
    expect(inferType(column(['Guld', 'Silver', 'Guld']), 0)).toBe('select');
    // Every value different: not a list of options.
    expect(inferType(column(['Anna', 'Bo', 'Cia']), 0)).toBe('text');
    expect(inferType(column(['', ' ']), 0)).toBe('text');
    expect(selectOptions(column(['Silver', 'Guld', 'Guld']), 0)).toEqual(['Guld', 'Silver']);
  });
});
