import { fetchStagedRows, type StagedRow, type StagedRowStatus } from '@/api/imports';
import { escapeCsvCell } from '@/lib/normalize/csvEscape';

/** One line of "Ladda ner felrapport": Rad, Källa, Kolumn, Värde, Problem. */
export interface ErrorReportLine {
  row: number;
  source: string;
  column: string;
  value: string;
  problem: string;
}

export interface ErrorReportLabels {
  /** The source of a row: "kunder.xlsx › Blad1". */
  source: (row: StagedRow) => string;
  /** The column an issue is about, or the row itself for `field: ''`. */
  column: (row: StagedRow, field: string) => string;
  /** The value shown for the field. */
  value: (row: StagedRow, field: string) => string;
  problem: (row: StagedRow, index: number) => string;
}

/** The report's lines for the given rows: one per issue, in row order. */
export function errorReportLines(
  rows: readonly StagedRow[],
  labels: ErrorReportLabels,
): ErrorReportLine[] {
  const lines: ErrorReportLine[] = [];
  for (const row of rows) {
    row.issues.forEach((issue, index) => {
      lines.push({
        row: row.source_row_number,
        source: labels.source(row),
        column: labels.column(row, issue.field),
        value: issue.field ? labels.value(row, issue.field) : '',
        problem: labels.problem(row, index),
      });
    });
  }
  return lines;
}

const DELIMITER = ';';

/** A spreadsheet-safe (#53) cell, quoted when it holds the delimiter, quotes or a newline. */
function csvCell(value: unknown): string {
  const text = escapeCsvCell(value);
  return /[;"\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

/**
 * The report as CSV for Excel: UTF-8 with a BOM (so å/ä/ö survive), `;` between cells
 * (Swedish Excel's list separator) and every cell escaped against formulas.
 */
export function errorReportCsv(
  headers: readonly string[],
  lines: readonly ErrorReportLine[],
): string {
  const rows = [
    headers.map(csvCell).join(DELIMITER),
    ...lines.map((line) =>
      [line.row, line.source, line.column, line.value, line.problem].map(csvCell).join(DELIMITER),
    ),
  ];
  return `\uFEFF${rows.join('\r\n')}\r\n`;
}

/** Statuses whose rows have problems to report; excluded rows are not imported. */
const REPORTED: readonly StagedRowStatus[] = ['error', 'warning'];

/**
 * Every row with an error or a warning, page by page, in file order: by the sources'
 * `position`, then row number.
 */
export async function fetchRowsWithIssues(
  slug: string,
  batchId: string,
  sourcePosition: (sourceId: string) => number,
): Promise<StagedRow[]> {
  const found: StagedRow[] = [];
  for (const status of REPORTED) {
    let after: string | null = null;
    do {
      const page = await fetchStagedRows(slug, batchId, { status }, after, 500);
      found.push(...page.rows);
      after = page.next;
    } while (after);
  }
  return found.sort(
    (a, b) =>
      sourcePosition(a.source_id) - sourcePosition(b.source_id) ||
      a.source_row_number - b.source_row_number,
  );
}

/** Offer the CSV as a download; nothing is stored on the server. */
export function downloadCsv(fileName: string, csv: string): void {
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
