/**
 * The browser-side import parser (#55): CSV and Excel files are read in a Web Worker and
 * never leave the browser. Only the columns the user maps later go to the staging API.
 */

export type FileKind = 'csv' | 'xlsx' | 'xls';

export type CsvEncoding = 'utf-8' | 'utf-16le' | 'windows-1252';

/** `,`, `;`, tab or `|`. */
export type Delimiter = ',' | ';' | '\t' | '|';

export const DELIMITERS: readonly Delimiter[] = [';', ',', '\t', '|'];

export interface SheetInfo {
  name: string;
  hidden: boolean;
  /** Rows in the sheet's used range (CSV: lines), before trimming empty ones. */
  rowCountEstimate: number;
}

export interface FileInspection {
  kind: FileKind;
  sizeBytes: number;
  /** Hex SHA-256 of the file's bytes. */
  sha256: string;
  sheets: SheetInfo[];
  detectedEncoding?: CsvEncoding;
  detectedDelimiter?: Delimiter;
}

/** s: text, n: number, b: boolean, d: date. */
export type CellType = 's' | 'n' | 'b' | 'd';

export interface Cell {
  /** The value as Excel displays it (NFC). */
  text: string;
  /**
   * The stored value: the number behind a formatted number, the boolean, or for a date
   * cell its ISO date (`YYYY-MM-DD`, or `YYYY-MM-DDTHH:MM:SS` with a time of day).
   * Absent for text.
   */
  raw?: string | number | boolean;
  type: CellType;
  /** The cell's number format, unless General. */
  numberFormat?: string;
}

export type ParseWarningCode =
  | 'ragged_row'
  | 'row_limit_reached'
  | 'number_precision_risk'
  /** CSV: a quote that does not close a field; the rows from there on are not reliable (#288). */
  | 'unclosed_quote';

export interface ParseWarning {
  code: ParseWarningCode;
  /** 1-based row number as a spreadsheet shows it (a CSV `sep=` line is not a row). */
  row?: number;
  /** 1-based column number. */
  column?: number;
}

export interface ReadOptions {
  /** Default: the first visible sheet. */
  sheetName?: string;
  /** 0-based index of the header row among the sheet's rows; default: detected. */
  headerRowIndex?: number;
  /** CSV only; default: detected. */
  encoding?: CsvEncoding;
  /** CSV only; default: the `sep=` line or the sniffed delimiter. */
  delimiter?: Delimiter;
  /** At most this many data rows (never more than MAX_DATA_ROWS). */
  maxRows?: number;
  /** Also return the sheet's first rows as text, before header detection (`preview`). */
  previewRows?: number;
}

export interface SheetData {
  headers: string[];
  rows: Cell[][];
  warnings: ParseWarning[];
  /** The header row used (detected or given), 0-based. */
  headerRowIndex: number;
  /** Each row's 1-based number in the sheet, as a spreadsheet shows it (empty rows skipped). */
  rowNumbers: number[];
  /**
   * With `previewRows`: the sheet's first rows as shown, from its first row (index 0, the
   * same numbering as `headerRowIndex`), trailing empty rows left out.
   */
  preview?: string[][];
}

export type ParseErrorCode = 'unsupported_type' | 'too_large' | 'unreadable';

export class ParseError extends Error {
  readonly code: ParseErrorCode;

  constructor(code: ParseErrorCode) {
    super(code);
    this.name = 'ParseError';
    this.code = code;
  }
}

export const MAX_FILE_BYTES = 15 * 1024 * 1024;
export const MAX_DATA_ROWS = 10_000;
/** A workbook whose parts claim more than this when unzipped is refused (zip bombs). */
export const MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024;
export const PARSE_TIMEOUT_MS = 60_000;

const KINDS: Record<string, FileKind> = {
  csv: 'csv',
  tsv: 'csv',
  txt: 'csv',
  xlsx: 'xlsx',
  xlsm: 'xlsx',
  xls: 'xls',
};

/** The parser for a file name, or null when the type is not supported. */
export function kindOf(fileName: string): FileKind | null {
  const extension = fileName.toLowerCase().split('.').pop() ?? '';
  return fileName.includes('.') ? (KINDS[extension] ?? null) : null;
}

/**
 * The file's kind, or a ParseError for a type or size the parser refuses. Lives here, not
 * in parse.ts, so the main thread can check a file without loading the parser libraries.
 */
export function acceptFile(name: string, sizeBytes: number): FileKind {
  const kind = kindOf(name);
  if (!kind) throw new ParseError('unsupported_type');
  if (sizeBytes > MAX_FILE_BYTES) throw new ParseError('too_large');
  return kind;
}
