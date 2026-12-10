import type {
  ImportShape,
  ImportTargetField,
  ImportTargetMember,
  ImportTargets,
} from '@/api/imports';
import type { Cell, SheetData } from '@/features/import/parse/types';
import { looksLikePersonalId } from '@/lib/normalize/personalId';

import { autoMap, type ColumnTarget, IGNORE, NOTE, SHAPE_ENTITIES, targetId } from './autoMap';
import { matchOwner, suggestOption } from './valueMatch';

/** What a select value becomes: an option, nothing, or a line in the import note. */
export type ValueChoice = { kind: 'option'; value: string } | { kind: 'empty' } | { kind: 'note' };

/** Who an "Ansvarig" value becomes: a member, nobody, or "Tidigare ansvarig: X" in the note. */
export type OwnerChoice = { kind: 'member'; userId: string } | { kind: 'none' } | { kind: 'note' };

/** One source's mapping in the wizard. */
export interface SourceMapping {
  /** The shape and headers it was made for: another shape, header row or sheet starts over. */
  shape: ImportShape;
  headers: string[];
  columns: ColumnTarget[];
  /** Columns the user changed ("Manuellt mappad"). */
  manual: boolean[];
  /** Per column (index) mapped to a select field: each distinct value's choice. */
  values: Record<number, Record<string, ValueChoice>>;
  /** Per distinct "Ansvarig" value, over all owner columns. */
  owners: Record<string, OwnerChoice>;
}

/** At most this many distinct values get their own row in the value panel. */
export const MAX_DISTINCT_VALUES = 100;
/** A mapped column is flagged when this share of its values look like personnummer. */
export const PERSONAL_ID_SHARE = 0.2;
/** Staging requests: at most 500 rows and well under the API's 900 KB. */
export const CHUNK_ROWS = 500;
export const CHUNK_BYTES = 850 * 1024;

/** The column's key in `column_mapping` and in staged cells: `c1`, `c2`, … */
export function columnKey(column: number): string {
  return `c${column + 1}`;
}

export const NOTE_KEY = 'note';

export function columnTexts(data: SheetData, column: number): string[] {
  return data.rows.map((row) => row[column]?.text ?? '');
}

/** Distinct non-empty values with their counts, most common first. */
export function distinctValues(data: SheetData, column: number): [string, number][] {
  const counts = new Map<string, number>();
  for (const text of columnTexts(data, column)) {
    const value = text.trim();
    if (value) counts.set(value, (counts.get(value) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'sv'));
}

export function targetField(
  targets: ImportTargets,
  target: ColumnTarget,
): ImportTargetField | undefined {
  if (target.kind !== 'field') return undefined;
  return targets.entities
    .find((item) => item.entity === target.entity)
    ?.fields.find((field) => field.field === target.field);
}

function defaultValues(
  data: SheetData,
  column: number,
  field: ImportTargetField,
  id: string,
): Record<string, ValueChoice> {
  const choices: Record<string, ValueChoice> = {};
  for (const [value] of distinctValues(data, column).slice(0, MAX_DISTINCT_VALUES)) {
    const option = suggestOption(value, field.options ?? [], id);
    choices[value] = option ? { kind: 'option', value: option } : { kind: 'empty' };
  }
  return choices;
}

function defaultOwners(
  data: SheetData,
  columns: readonly ColumnTarget[],
  members: readonly ImportTargetMember[],
  current: Record<string, OwnerChoice> = {},
): Record<string, OwnerChoice> {
  const owners: Record<string, OwnerChoice> = {};
  columns.forEach((target, column) => {
    if (target.kind !== 'field' || target.field !== 'owner') return;
    for (const [value] of distinctValues(data, column)) {
      const kept = current[value];
      if (kept) {
        owners[value] = kept;
        continue;
      }
      const userId = matchOwner(value, members);
      owners[value] = userId ? { kind: 'member', userId } : { kind: 'note' };
    }
  });
  return owners;
}

/** Value and owner choices for the columns as mapped now (kept where they still apply). */
export function withDefaults(
  mapping: Omit<SourceMapping, 'values' | 'owners'> & Partial<SourceMapping>,
  data: SheetData,
  targets: ImportTargets,
): SourceMapping {
  const values: Record<number, Record<string, ValueChoice>> = {};
  mapping.columns.forEach((target, column) => {
    const field = targetField(targets, target);
    if (field?.type !== 'select') return;
    values[column] =
      mapping.values?.[column] ?? defaultValues(data, column, field, targetId(target));
  });
  return {
    ...mapping,
    values,
    owners: defaultOwners(data, mapping.columns, targets.members, mapping.owners),
  };
}

/** The saved mapping of a source, when it was made for the same headers. */
interface SavedMapping {
  version?: number;
  headers?: unknown;
  targets?: unknown;
  manual?: unknown;
}

export function sameHeaders(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((header, index) => header === b[index]);
}

function isTarget(value: unknown, targets: ImportTargets): value is ColumnTarget {
  if (!value || typeof value !== 'object') return false;
  const target = value as ColumnTarget;
  if (target.kind === 'ignore' || target.kind === 'note') return true;
  return target.kind === 'field' && targetField(targets, target) !== undefined;
}

/** The columns of a saved mapping (`column_mapping`), if made for the same headers. */
function savedColumns(
  saved: unknown,
  headers: readonly string[],
  targets: ImportTargets,
): Pick<SourceMapping, 'columns' | 'manual'> | null {
  if (!saved || typeof saved !== 'object') return null;
  const { version, headers: savedHeaders, targets: columns, manual } = saved as SavedMapping;
  if (version !== 1 || !Array.isArray(savedHeaders) || !Array.isArray(columns)) return null;
  if (!sameHeaders(savedHeaders as string[], headers) || columns.length !== headers.length) {
    return null;
  }
  return {
    // A field deactivated since then is "Ignorera" again.
    columns: columns.map((target) => (isTarget(target, targets) ? target : IGNORE)),
    manual: headers.map((_, index) => Array.isArray(manual) && manual[index] === true),
  };
}

/** A source's first mapping: the saved one for the same headers, otherwise the auto-mapper's. */
export function initialMapping(
  data: SheetData,
  shape: ImportShape,
  targets: ImportTargets,
  saved: unknown,
): SourceMapping {
  const restored = savedColumns(saved, data.headers, targets);
  const columns =
    restored?.columns ??
    autoMap({
      headers: data.headers,
      columns: data.headers.map((_, column) => columnTexts(data, column)),
      shape,
      targets,
    });
  return withDefaults(
    {
      shape,
      headers: [...data.headers],
      columns,
      manual: restored?.manual ?? columns.map(() => false),
    },
    data,
    targets,
  );
}

/** Mapped columns where at least 20 % of the non-empty values look like a personnummer. */
export function personalIdColumns(data: SheetData, mapping: SourceMapping): number[] {
  const flagged: number[] = [];
  mapping.columns.forEach((target, column) => {
    if (target.kind === 'ignore') return;
    const present = columnTexts(data, column).filter((text) => text.trim());
    if (present.length === 0) return;
    const hits = present.filter((text) => looksLikePersonalId(text)).length;
    if (hits / present.length >= PERSONAL_ID_SHARE) flagged.push(column);
  });
  return flagged;
}

/**
 * `column_mapping` as the API stores it (#54, versioned): which entity and field each
 * column fills (the import note under `note`), the value and owner choices, and the
 * headers and targets the wizard needs to resume.
 */
export function columnMappingJson(mapping: SourceMapping, shape: ImportShape) {
  const primary = SHAPE_ENTITIES[shape][0];
  const columns: Record<string, { entity: string; field: string; header?: string }> = {};
  const notes: string[] = [];
  const values: Record<string, Record<string, string | null>> = {};
  mapping.columns.forEach((target, column) => {
    const key = columnKey(column);
    if (target.kind === 'field') {
      columns[key] = {
        entity: target.entity,
        field: target.field,
        header: mapping.headers[column],
      };
    } else if (target.kind === 'note') {
      notes.push(key);
    }
    const choices = mapping.values[column];
    if (choices && target.kind === 'field') {
      values[key] = Object.fromEntries(
        Object.entries(choices).map(([value, choice]) => [
          value,
          choice.kind === 'option' ? choice.value : choice.kind === 'note' ? 'note' : null,
        ]),
      );
    }
  });
  if (primary) columns[NOTE_KEY] = { entity: primary, field: 'import_note' };
  const owners = Object.fromEntries(
    Object.entries(mapping.owners).map(([value, choice]) => [
      value,
      choice.kind === 'member' ? choice.userId : choice.kind === 'note' ? 'note' : null,
    ]),
  );
  return {
    version: 1,
    columns,
    notes,
    values,
    owners,
    headers: mapping.headers,
    targets: mapping.columns,
    manual: mapping.manual,
  };
}

export type StagedCell = string | number | boolean | null;

export interface StagedRow {
  row: number;
  cells: Record<string, StagedCell>;
}

/**
 * A cell as the API gets it: for an amount the number behind a formatted number, for a
 * date its ISO date; otherwise the text as the file shows it (a phone number or postal
 * code stored as a number keeps its formatting that way).
 */
function cellValue(cell: Cell, field: ImportTargetField | undefined): StagedCell {
  if (field?.type === 'amount' && cell.type === 'n' && typeof cell.raw === 'number') {
    return cell.raw;
  }
  if (cell.type === 'd' && typeof cell.raw === 'string') return cell.raw;
  return cell.text;
}

/**
 * The rows to stage (#54): mapped columns only. Select values become option values,
 * "Ansvarig" becomes a member id, and everything routed to the note becomes one
 * `note` cell, a line per value ("Kolumnrubrik: värde", "Tidigare ansvarig: X").
 * Ignored columns are never part of a row.
 */
export function buildStagedRows(
  data: SheetData,
  mapping: SourceMapping,
  targets: ImportTargets,
): StagedRow[] {
  const fields = mapping.columns.map((target) => targetField(targets, target));
  return data.rows.map((row, index) => {
    const cells: Record<string, StagedCell> = {};
    const lines: string[] = [];
    mapping.columns.forEach((target, column) => {
      const cell = row[column];
      const text = cell?.text.trim() ?? '';
      const header = mapping.headers[column] ?? columnKey(column);
      if (target.kind === 'ignore' || !cell || !text) return;
      if (target.kind === 'note') {
        lines.push(`${header}: ${text}`);
        return;
      }
      const key = columnKey(column);
      if (target.field === 'owner') {
        const choice = mapping.owners[text];
        if (choice?.kind === 'member') cells[key] = choice.userId;
        else if (choice?.kind === 'note') lines.push(`${OWNER_NOTE_PREFIX}${text}`);
        return;
      }
      const choices = mapping.values[column];
      if (choices) {
        const choice = choices[text];
        if (choice?.kind === 'option') cells[key] = choice.value;
        else if (choice?.kind === 'note') lines.push(`${header}: ${text}`);
        return;
      }
      cells[key] = cellValue(cell, fields[column]);
    });
    if (lines.length > 0) cells[NOTE_KEY] = lines.join('\n');
    return { row: data.rowNumbers[index] ?? index + 2, cells };
  });
}

/** "Tidigare ansvarig: " — kept in Swedish in the note, like the column headers. */
export const OWNER_NOTE_PREFIX = 'Tidigare ansvarig: ';

/** Staging chunks of at most 500 rows and about 850 KB of JSON. */
export function chunkRows(rows: readonly StagedRow[]): StagedRow[][] {
  const chunks: StagedRow[][] = [];
  let current: StagedRow[] = [];
  let bytes = 0;
  for (const row of rows) {
    const size = new TextEncoder().encode(JSON.stringify(row)).byteLength + 1;
    if (current.length > 0 && (current.length >= CHUNK_ROWS || bytes + size > CHUNK_BYTES)) {
      chunks.push(current);
      current = [];
      bytes = 0;
    }
    current.push(row);
    bytes += size;
  }
  if (current.length > 0) chunks.push(current);
  return chunks;
}

export { IGNORE, NOTE };
