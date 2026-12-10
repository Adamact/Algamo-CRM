// @vitest-environment node
import { describe, expect, it } from 'vitest';
import * as XLSX from 'xlsx';

import type { ImportTargetField } from '@/api/imports';
import { autoMap, IGNORE, targetId } from '@/features/import/mapping/autoMap';
import { readSheetBytes } from '@/features/import/parse/parse';
import { targetsFor } from '@/test/importTargets';

import {
  instructionRows,
  TEMPLATE_IDS,
  TEMPLATES,
  templateColumns,
  templateCsv,
  templateXlsx,
} from './buildTemplate';

const CUSTOM: ImportTargetField[] = [
  {
    field: 'cf_niva',
    type: 'select',
    custom: true,
    label: 'Nivå',
    options: [
      { value: 'guld', label: 'Guld' },
      { value: 'silver', label: 'Silver' },
    ],
  },
  { field: 'cf_medlemsnummer', type: 'text', custom: true, label: 'Medlemsnummer' },
];

describe.each(TEMPLATE_IDS)('the %s template', (id) => {
  const spec = TEMPLATES[id];
  const targets = targetsFor(spec.shape, CUSTOM);
  const columns = templateColumns(spec, targets);

  it.each(['xlsx', 'csv'] as const)(
    'maps 100 %% of its columns when re-uploaded (%s)',
    async (format) => {
      const bytes =
        format === 'csv'
          ? new TextEncoder().encode(templateCsv(columns))
          : new Uint8Array(await templateXlsx(columns));
      const data = readSheetBytes(`${spec.fileName}.${format}`, bytes, {});
      expect(data.headers).toEqual(columns.map((column) => column.header));
      expect(data.rows).toHaveLength(2);
      const mapping = autoMap({
        headers: data.headers,
        columns: data.headers.map((_, index) => data.rows.map((row) => row[index]?.text ?? '')),
        shape: spec.shape,
        targets,
      });
      expect(
        Object.fromEntries(
          data.headers.map((header, i) => [header, targetId(mapping[i] ?? IGNORE)]),
        ),
      ).toEqual(Object.fromEntries(columns.map((column) => [column.header, column.target])));
    },
  );

  it('uses RFC 2606 domains only and lists the allowed values', () => {
    const text = JSON.stringify(columns.map((column) => column.examples));
    for (const match of text.matchAll(/@([a-z0-9.-]+)|https?:\/\/(?:www\.)?([a-z0-9.-]+)/g)) {
      const domain = match[1] ?? match[2] ?? '';
      expect(
        /(^|\.)example\.(com|org|net)$|\.example$/.test(domain) || domain === 'linkedin.com',
      ).toBe(true);
    }
    const instructions = instructionRows(columns);
    expect(instructions[0]).toEqual(['Kolumn', 'Beskrivning', 'Tillåtna värden']);
    if (spec.shape === 'deals_with_company_contact') {
      expect(instructions.find((row) => row[0] === 'Steg')?.[2]).toBe('Ny, Offert skickad');
    }
    if (spec.shape === 'companies') {
      expect(instructions.find((row) => row[0] === 'Källa')?.[2]).toBe(
        'Google-sökning, Tips från någon, Annat',
      );
    }
  });
});

describe('templates', () => {
  it("include the org's custom fields and options, and only its own", () => {
    const columns = templateColumns(TEMPLATES.kunder, targetsFor('companies', CUSTOM));
    expect(columns.map((column) => column.header).slice(-2)).toEqual(['Nivå', 'Medlemsnummer']);
    expect(columns.find((column) => column.header === 'Nivå')?.examples).toEqual([
      'Guld',
      'Silver',
    ]);
    const plain = templateColumns(TEMPLATES.kunder, targetsFor('companies'));
    expect(plain.map((column) => column.header)).not.toContain('Nivå');
    // Without the targets (no permission, offline): the standard columns only.
    expect(templateColumns(TEMPLATES.kunder, null)).toHaveLength(TEMPLATES.kunder.columns.length);
  });

  it('writes a semicolon CSV with a BOM, and a workbook with "Mall" and "Instruktioner"', async () => {
    const columns = templateColumns(TEMPLATES.affarer, targetsFor('deals_with_company_contact'));
    const csv = templateCsv(columns);
    expect(csv.startsWith('\uFEFFAffär;Steg;Belopp;')).toBe(true);
    expect(csv.split('\r\n')).toHaveLength(4);
    const book = XLSX.read(new Uint8Array(await templateXlsx(columns)), { type: 'array' });
    expect(book.SheetNames).toEqual(['Mall', 'Instruktioner']);
  });
});
