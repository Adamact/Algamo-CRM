import { detectHeaderRow, uniqueHeaders } from './headerDetection';
import {
  type Cell,
  MAX_DATA_ROWS,
  type ParseWarning,
  type ParseWarningCode,
  type ReadOptions,
  type SheetData,
} from './types';

export const EMPTY_CELL: Cell = { text: '', type: 's' };

function isEmptyRow(row: readonly Cell[]): boolean {
  return row.every((cell) => cell.text.trim() === '');
}

/** Drops trailing rows and columns with nothing in them. */
export function trimGrid(grid: Cell[][]): Cell[][] {
  let end = grid.length;
  while (end > 0 && isEmptyRow(grid[end - 1] ?? [])) end -= 1;
  const rows = grid.slice(0, end);
  let width = 0;
  for (const row of rows) {
    for (let column = row.length - 1; column >= width; column -= 1) {
      if ((row[column]?.text ?? '').trim() !== '') {
        width = column + 1;
        break;
      }
    }
  }
  return rows.map((row) => row.slice(0, width));
}

/**
 * Headers and data rows from a sheet's grid (row 0 is the sheet's first row). Rows above
 * the header and empty rows are left out; a row with fewer or more cells than the header
 * is padded or cut with a `ragged_row` warning; at most MAX_DATA_ROWS rows, with
 * `row_limit_reached` when there were more. `warnCell` adds a warning for a data cell.
 */
export function buildSheet(
  grid: Cell[][],
  options: Pick<ReadOptions, 'headerRowIndex' | 'maxRows' | 'previewRows'>,
  warnCell?: (cell: Cell) => ParseWarningCode | null,
): SheetData {
  const headerRowIndex =
    options.headerRowIndex ?? detectHeaderRow(grid.map((row) => row.map((cell) => cell.text)));
  const preview = options.previewRows ? { preview: previewOf(grid, options.previewRows) } : {};
  const headerRow = grid[headerRowIndex];
  if (!headerRow) {
    return { headers: [], rows: [], warnings: [], headerRowIndex, rowNumbers: [], ...preview };
  }

  const headers = uniqueHeaders(headerRow.map((cell) => cell.text));
  const width = headers.length;
  const limit = Math.min(options.maxRows ?? MAX_DATA_ROWS, MAX_DATA_ROWS);
  const rows: Cell[][] = [];
  const rowNumbers: number[] = [];
  const warnings: ParseWarning[] = [];

  for (let index = headerRowIndex + 1; index < grid.length; index += 1) {
    const source = grid[index] ?? [];
    if (isEmptyRow(source)) continue;
    if (rows.length >= limit) {
      if (limit === MAX_DATA_ROWS) warnings.push({ code: 'row_limit_reached', row: index + 1 });
      break;
    }
    if (source.length !== width) warnings.push({ code: 'ragged_row', row: index + 1 });
    const row = Array.from({ length: width }, (_, column) => source[column] ?? EMPTY_CELL);
    if (warnCell) {
      row.forEach((cell, column) => {
        const code = warnCell(cell);
        if (code) warnings.push({ code, row: index + 1, column: column + 1 });
      });
    }
    rows.push(row);
    rowNumbers.push(index + 1);
  }
  return { headers, rows, warnings, headerRowIndex, rowNumbers, ...preview };
}

function previewOf(grid: Cell[][], count: number): string[][] {
  const rows = grid.slice(0, count);
  while (rows.length > 0 && isEmptyRow(rows[rows.length - 1] ?? [])) rows.pop();
  return rows.map((row) => row.map((cell) => cell.text));
}
