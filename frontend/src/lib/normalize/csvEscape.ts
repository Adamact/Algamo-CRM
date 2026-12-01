/**
 * Spreadsheet-injection guard for CSV cells built in the browser (the import error report,
 * #58). The twin of `escape_csv_cell` in src/crm/normalize/csv_safety.py (#27, #53);
 * tests/fixtures/normalize/vectors.json keeps the two identical.
 */
const FORMULA_START = ['=', '+', '-', '@', '\t', '\r'];

export function escapeCsvCell(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  const text = String(value);
  return FORMULA_START.some((start) => text.startsWith(start)) ? `'${text}` : text;
}
