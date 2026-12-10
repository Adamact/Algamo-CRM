import { describe, expect, it } from 'vitest';

import type { StagedRow } from '@/api/imports';

import { errorReportCsv, errorReportLines } from './errorReport';

const HEADERS = ['Rad', 'Källa', 'Kolumn', 'Värde', 'Problem'] as const;

function row(partial: Partial<StagedRow>): StagedRow {
  return {
    id: 'r1',
    batch_id: 'b1',
    source_id: 's1',
    source_row_number: 2,
    entity_type: 'contact',
    group_key: 'g',
    values: {},
    issues: [],
    status: 'error',
    planned_action: null,
    updated_at: '2026-12-08T10:00:00Z',
    ...partial,
  };
}

const labels = {
  source: () => 'kontakter.csv',
  column: (_row: StagedRow, field: string) => (field ? `fält:${field}` : 'Hela raden'),
  value: (r: StagedRow, field: string) =>
    String(r.issues.find((issue) => issue.field === field)?.input ?? r.values[field] ?? ''),
  problem: (r: StagedRow, index: number) => `problem ${r.issues[index]?.code ?? ''}`,
};

describe('error report (#58)', () => {
  it('has one line per issue, a row-level issue without a value', () => {
    const lines = errorReportLines(
      [
        row({
          source_row_number: 3,
          issues: [
            { field: 'email', code: 'invalid_email', severity: 'error', params: {}, input: 'åsa@' },
            { field: '', code: 'required_missing', severity: 'error', params: {} },
          ],
        }),
        row({ id: 'r2', source_row_number: 7, status: 'valid' }),
      ],
      labels,
    );
    expect(lines).toEqual([
      {
        row: 3,
        source: 'kontakter.csv',
        column: 'fält:email',
        value: 'åsa@',
        problem: 'problem invalid_email',
      },
      {
        row: 3,
        source: 'kontakter.csv',
        column: 'Hela raden',
        value: '',
        problem: 'problem required_missing',
      },
    ]);
  });

  it('is CSV for Excel: BOM, semicolons, CRLF, formulas as text and å/ä/ö intact', () => {
    const csv = errorReportCsv(HEADERS, [
      { row: 4, source: 'Ö-listan.csv', column: 'Namn', value: '=1+1', problem: 'Fel; "här"' },
      { row: 5, source: 'a.csv', column: 'Ort', value: 'Växjö\nCentrum', problem: '+46 saknas' },
    ]);
    expect(csv.charCodeAt(0)).toBe(0xfeff);
    const lines = csv.slice(1).split('\r\n');
    expect(lines[0]).toBe('Rad;Källa;Kolumn;Värde;Problem');
    expect(lines[1]).toBe(`4;Ö-listan.csv;Namn;'=1+1;"Fel; ""här"""`);
    // A newline inside a cell stays inside its quotes; rows end with CRLF.
    expect(lines[2]).toBe(
      ['5;a.csv;Ort;"Växjö', `Centrum";'+46 saknas`].join(String.fromCharCode(10)),
    );
    expect(lines).toHaveLength(4);
    expect(csv.endsWith('\r\n')).toBe(true);
    // UTF-8 bytes: the BOM, then å/ä/ö as two bytes each.
    const bytes = new TextEncoder().encode(csv);
    expect([...bytes.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
    expect(new TextDecoder().decode(bytes)).toContain('Växjö');
  });
});
