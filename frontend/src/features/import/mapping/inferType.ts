import type { CustomType } from '@/api/customFields';
import type { SheetData } from '@/features/import/parse/types';

import { distinctValues } from './sourceMapping';

/** A select field is suggested for at most this many distinct values. */
export const MAX_SELECT_OPTIONS = 20;

const BOOLEAN = new Set(['ja', 'nej', 'yes', 'no', 'sant', 'falskt', 'true', 'false', 'x']);
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const NUMBER = /^-?\d{1,3}(?:[ \u00a0]?\d{3})*(?:[.,]\d+)?$|^-?\d+(?:[.,]\d+)?$/;
const URL_LIKE = /^(https?:\/\/|www\.)\S+$/i;

/**
 * The type "+ Skapa nytt fält…" suggests for a column (#57): Ja/Nej, Datum, Tal or
 * Webbadress when every value is one; Val when it has at most 20 distinct values that
 * repeat; Text otherwise. The admin can change it in the dialog.
 */
export function inferType(data: SheetData, column: number): CustomType {
  const cells = data.rows
    .map((row) => row[column])
    .filter((cell) => cell !== undefined && cell.text.trim() !== '');
  if (cells.length === 0) return 'text';
  const texts = cells.map((cell) => cell?.text.trim() ?? '');
  if (texts.every((text) => BOOLEAN.has(text.toLowerCase()))) return 'boolean';
  if (cells.every((cell) => cell?.type === 'd' || ISO_DATE.test(cell?.text.trim() ?? ''))) {
    return 'date';
  }
  if (cells.every((cell) => cell?.type === 'n' || NUMBER.test(cell?.text.trim() ?? ''))) {
    return 'number';
  }
  if (texts.every((text) => URL_LIKE.test(text))) return 'url';
  const distinct = distinctValues(data, column).length;
  if (distinct <= MAX_SELECT_OPTIONS && distinct < texts.length) return 'select';
  return 'text';
}

/** The options a new select field starts with: the column's distinct values. */
export function selectOptions(data: SheetData, column: number): string[] {
  return distinctValues(data, column)
    .slice(0, MAX_SELECT_OPTIONS)
    .map(([value]) => value);
}
