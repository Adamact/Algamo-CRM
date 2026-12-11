// @vitest-environment node
import { describe, expect, it } from 'vitest';

import type { ImportTargetField } from '@/api/imports';
import type { Cell, SheetData } from '@/features/import/parse/types';
import { targetsFor } from '@/test/importTargets';

import { applyTemplate, templateFromMapping } from './applyTemplate';
import { IGNORE } from './autoMap';
import { normalizeHeader } from './fold';
import vectors from './foldVectors.json';
import { initialMapping, type SourceMapping } from './sourceMapping';

const text = (value: string): Cell => ({ text: value, type: 's' });

function sheet(headers: string[], rows: string[][]): SheetData {
  return {
    headers,
    rows: rows.map((row) => row.map(text)),
    warnings: [],
    headerRowIndex: 0,
    rowNumbers: rows.map((_, index) => index + 2),
  };
}

const NIVA: ImportTargetField = {
  field: 'cf_niva',
  type: 'select',
  custom: true,
  label: 'Nivå',
  options: [
    { value: 'guld', label: 'Guld' },
    { value: 'silver', label: 'Silver' },
  ],
};

const HEADERS = ['Företag', 'Org.nr', 'Källa', 'Nivå', 'Ansvarig'];
const ROWS = [
  ['Exempel Grossisten AB', '556677-8899', 'Google', 'Guld', 'Anna'],
  ['Nybolaget AB', '', 'Tips', 'Silver', 'Erik'],
];

/** The mapping a user made by hand for the first file, as it is saved. */
function savedTemplate() {
  const targets = targetsFor('companies', [NIVA]);
  const data = sheet(HEADERS, ROWS);
  const mapping: SourceMapping = initialMapping(data, 'companies', targets, null);
  const manual: SourceMapping = {
    ...mapping,
    columns: [
      { kind: 'field', entity: 'company', field: 'name' },
      { kind: 'field', entity: 'company', field: 'org_number' },
      { kind: 'field', entity: 'company', field: 'lead_source' },
      { kind: 'field', entity: 'company', field: 'cf_niva' },
      { kind: 'field', entity: 'company', field: 'owner' },
    ],
    values: {
      2: { Google: { kind: 'option', value: 'google' }, Tips: { kind: 'note' } },
      3: { Guld: { kind: 'option', value: 'guld' }, Silver: { kind: 'option', value: 'silver' } },
    },
    owners: { Anna: { kind: 'member', userId: 'u1' }, Erik: { kind: 'member', userId: 'u2' } },
  };
  return templateFromMapping(manual);
}

describe('fold vectors shared with the server (#66)', () => {
  it.each(vectors.headers)('folds %j to %j', (header, folded) => {
    expect(normalizeHeader(header)).toBe(folded);
  });
});

describe('applyTemplate (#66)', () => {
  it('maps every column of the same file again, with its value and owner choices', () => {
    const template = savedTemplate();
    const targets = targetsFor('companies', [NIVA]);
    const result = applyTemplate(template, sheet(HEADERS, ROWS), 'companies', targets);

    expect(result.missing).toEqual([]);
    expect(result.gone).toEqual([]);
    expect(result.mapping.columns.every((target) => target.kind === 'field')).toBe(true);
    expect(result.mapping.columns).toEqual(template.columns.map((column) => column.target));
    expect(result.mapping.values[2]).toEqual({
      Google: { kind: 'option', value: 'google' },
      Tips: { kind: 'note' },
    });
    expect(result.mapping.owners).toEqual({
      Anna: { kind: 'member', userId: 'u1' },
      Erik: { kind: 'member', userId: 'u2' },
    });
  });

  it('applies to a changed file in part: moved, renamed and new columns', () => {
    const template = savedTemplate();
    const targets = targetsFor('companies', [NIVA]);
    // "Org.nr" renamed, "Telefon" added, the rest moved and spelt without å/ä/ö.
    const data = sheet(
      ['Ansvarig', 'Foretag', 'Organisationsnummer', 'Kalla', 'Niva', 'Telefon'],
      [['Anna', 'Exempel Grossisten AB', '556677-8899', 'Annat', 'Guld', '08-123 45 67']],
    );
    const result = applyTemplate(template, data, 'companies', targets);

    expect(result.missing).toEqual(['Org.nr']);
    expect(result.mapping.columns).toEqual([
      { kind: 'field', entity: 'company', field: 'owner' },
      { kind: 'field', entity: 'company', field: 'name' },
      IGNORE,
      { kind: 'field', entity: 'company', field: 'lead_source' },
      { kind: 'field', entity: 'company', field: 'cf_niva' },
      IGNORE,
    ]);
    // A value the template does not know gets the usual suggestion.
    expect(result.mapping.values[3]).toEqual({ Annat: { kind: 'option', value: 'annat' } });
    expect(result.mapping.manual).toEqual([true, true, false, true, true, false]);
  });

  it('falls back where a field, option or member no longer exists', () => {
    const template = savedTemplate();
    // "Nivå" lost its option "silver"; Erik left the organization; "Källa" is gone.
    const base = targetsFor('companies', [
      { ...NIVA, options: [{ value: 'guld', label: 'Guld' }] },
    ]);
    const targets = {
      ...base,
      entities: base.entities.map((entity) => ({
        ...entity,
        fields: entity.fields.filter((field) => field.field !== 'lead_source'),
      })),
      members: base.members.filter((member) => member.user_id !== 'u2'),
    };
    const result = applyTemplate(template, sheet(HEADERS, ROWS), 'companies', targets);

    expect(result.gone).toEqual([
      { kind: 'field', header: 'Källa' },
      { kind: 'option', header: 'Nivå', value: 'Silver' },
      { kind: 'owner', value: 'Erik' },
    ]);
    expect(result.mapping.columns[2]).toEqual(IGNORE);
    expect(result.mapping.values[3]).toEqual({
      Guld: { kind: 'option', value: 'guld' },
      Silver: { kind: 'empty' },
    });
    expect(result.mapping.owners.Erik).toEqual({ kind: 'none' });
    expect(result.mapping.owners.Anna).toEqual({ kind: 'member', userId: 'u1' });
  });
});
