import * as XLSX from 'xlsx';

import { buildSheet, EMPTY_CELL, trimGrid } from './sheetData';
import {
  type Cell,
  type ParseWarningCode,
  ParseError,
  type ReadOptions,
  type SheetData,
  type SheetInfo,
} from './types';

const SECONDS_PER_DAY = 86_400;
/** 11 digits and more lose precision when Excel shows them as `1.64E+11`. */
const PRECISION_RISK = 1e10;

/**
 * The ISO date of an Excel serial, without local time: `YYYY-MM-DD`, or with the time
 * of day `YYYY-MM-DDTHH:MM:SS`. The 1900 system counts the non-existent 29 February
 * 1900 (serial 60), so serials from 61 count from 30 December 1899.
 */
export function serialToIso(serial: number, date1904: boolean): string {
  const total = Math.round(serial * SECONDS_PER_DAY);
  const days = Math.floor(total / SECONDS_PER_DAY);
  const seconds = total - days * SECONDS_PER_DAY;
  const epoch = date1904
    ? Date.UTC(1904, 0, 1)
    : days >= 61
      ? Date.UTC(1899, 11, 30)
      : Date.UTC(1899, 11, 31);
  const iso = new Date(epoch + (days * SECONDS_PER_DAY + seconds) * 1000).toISOString();
  return seconds === 0 ? iso.slice(0, 10) : iso.slice(0, 19);
}

/** Reads a workbook without evaluating anything: formulas keep their cached values. */
export function readWorkbook(bytes: Uint8Array): XLSX.WorkBook {
  try {
    return XLSX.read(bytes, {
      type: 'array',
      cellNF: true,
      cellDates: false, // dates via serialToIso, never through local time
      cellFormula: false,
      cellHTML: false,
      cellStyles: false,
      bookVBA: false,
    });
  } catch {
    throw new ParseError('unreadable');
  }
}

function isDate1904(workbook: XLSX.WorkBook): boolean {
  return Boolean(workbook.Workbook?.WBProps?.date1904);
}

export function listSheets(workbook: XLSX.WorkBook): SheetInfo[] {
  return workbook.SheetNames.map((name, index) => {
    const ref = workbook.Sheets[name]?.['!ref'];
    return {
      name: name.normalize('NFC'),
      hidden: (workbook.Workbook?.Sheets?.[index]?.Hidden ?? 0) > 0,
      rowCountEstimate: ref ? XLSX.utils.decode_range(ref).e.r + 1 : 0,
    };
  });
}

function toCell(cell: XLSX.CellObject | undefined, date1904: boolean): Cell {
  if (!cell || cell.v === undefined || cell.v === null) return EMPTY_CELL;
  const format = typeof cell.z === 'string' && cell.z !== 'General' ? cell.z : undefined;
  switch (cell.t) {
    case 'n': {
      const value = cell.v as number;
      if (format && XLSX.SSF.is_date(format)) {
        return {
          text: XLSX.SSF.format(format, value, { date1904 }).normalize('NFC'),
          raw: serialToIso(value, date1904),
          type: 'd',
          numberFormat: format,
        };
      }
      const text = (cell.w ?? String(value)).normalize('NFC');
      return format
        ? { text, raw: value, type: 'n', numberFormat: format }
        : { text, raw: value, type: 'n' };
    }
    case 'b': {
      const value = Boolean(cell.v);
      return { text: cell.w ?? (value ? 'TRUE' : 'FALSE'), raw: value, type: 'b' };
    }
    case 'd': {
      // Only with cellDates, which is off; kept for safety.
      const iso = cell.v instanceof Date ? cell.v.toISOString().slice(0, 10) : String(cell.v);
      return { text: cell.w ?? iso, raw: iso, type: 'd' };
    }
    case 'e':
      return { text: cell.w ?? '#N/A', type: 's' };
    default:
      return { text: String(cell.v).normalize('NFC'), type: 's' };
  }
}

/** Every cell of a sheet from A1, with merged values repeated across their range. */
function sheetGrid(sheet: XLSX.WorkSheet, date1904: boolean): Cell[][] {
  const ref = sheet['!ref'];
  if (!ref) return [];
  const range = XLSX.utils.decode_range(ref);
  const grid: Cell[][] = [];
  for (let row = 0; row <= range.e.r; row += 1) {
    const cells: Cell[] = [];
    for (let column = 0; column <= range.e.c; column += 1) {
      cells.push(toCell(sheet[XLSX.utils.encode_cell({ r: row, c: column })], date1904));
    }
    grid.push(cells);
  }
  for (const merge of sheet['!merges'] ?? []) {
    const value = grid[merge.s.r]?.[merge.s.c];
    if (!value) continue;
    for (let row = merge.s.r; row <= merge.e.r; row += 1) {
      for (let column = merge.s.c; column <= merge.e.c; column += 1) {
        const target = grid[row];
        if (target && column < target.length) target[column] = value;
      }
    }
  }
  return trimGrid(grid);
}

function precisionRisk(cell: Cell): ParseWarningCode | null {
  return cell.type === 'n' &&
    typeof cell.raw === 'number' &&
    Math.abs(cell.raw) >= PRECISION_RISK &&
    /e\+?\d/i.test(cell.text)
    ? 'number_precision_risk'
    : null;
}

export function readSheetFromWorkbook(
  workbook: XLSX.WorkBook,
  options: ReadOptions = {},
): SheetData {
  const sheets = listSheets(workbook);
  const name =
    options.sheetName ?? sheets.find((sheet) => !sheet.hidden)?.name ?? sheets[0]?.name ?? '';
  const index = sheets.findIndex((sheet) => sheet.name === name);
  const sheetName = workbook.SheetNames[index];
  const sheet = sheetName === undefined ? undefined : workbook.Sheets[sheetName];
  if (!sheet) throw new ParseError('unreadable');
  return buildSheet(sheetGrid(sheet, isDate1904(workbook)), options, precisionRisk);
}
