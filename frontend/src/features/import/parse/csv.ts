import Papa from 'papaparse';

import { buildSheet } from './sheetData';
import {
  type Cell,
  type CsvEncoding,
  type Delimiter,
  DELIMITERS,
  type ReadOptions,
  type SheetData,
} from './types';

const SNIFF_LINES = 50;
const SEP_LINE = /^sep=(.)\r?\n/i;

function hasPrefix(bytes: Uint8Array, prefix: readonly number[]): boolean {
  return prefix.every((byte, index) => bytes[index] === byte);
}

/** The encoding of a delimited file: its BOM, else UTF-8 if it decodes strictly, else Windows-1252. */
export function detectEncoding(bytes: Uint8Array): CsvEncoding {
  if (hasPrefix(bytes, [0xef, 0xbb, 0xbf])) return 'utf-8';
  if (hasPrefix(bytes, [0xff, 0xfe])) return 'utf-16le';
  try {
    new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    return 'utf-8';
  } catch {
    return 'windows-1252';
  }
}

/** The text of a delimited file, NFC-normalised (a BOM is dropped). */
export function decodeText(bytes: Uint8Array, encoding: CsvEncoding): string {
  return new TextDecoder(encoding).decode(bytes).normalize('NFC');
}

/** Excel's `sep=;` first line: the delimiter it names, and the text without the line. */
export function stripSepLine(text: string): { text: string; delimiter: Delimiter | null } {
  const match = SEP_LINE.exec(text);
  if (!match) return { text, delimiter: null };
  const named = match[1] as Delimiter;
  return {
    text: text.slice(match[0].length),
    delimiter: DELIMITERS.includes(named) ? named : null,
  };
}

/**
 * The delimiter among `;`, `,`, tab and `|` whose column count is most consistent over
 * the first 50 lines (more columns wins a tie). `,` when nothing splits the lines.
 */
export function sniffDelimiter(text: string): Delimiter {
  let best: { delimiter: Delimiter; share: number; columns: number } | null = null;
  for (const delimiter of DELIMITERS) {
    const { data } = Papa.parse<string[]>(text, { delimiter, preview: SNIFF_LINES });
    const counts = data.filter((row) => !(row.length === 1 && row[0] === '')).map((r) => r.length);
    if (counts.length === 0) continue;
    const frequency = new Map<number, number>();
    for (const count of counts) frequency.set(count, (frequency.get(count) ?? 0) + 1);
    const [columns, times] = [...frequency.entries()].sort(
      (a, b) => b[1] - a[1] || b[0] - a[0],
    )[0] ?? [1, 0];
    if (columns < 2) continue;
    const share = times / counts.length;
    if (!best || share > best.share || (share === best.share && columns > best.columns)) {
      best = { delimiter, share, columns };
    }
  }
  return best?.delimiter ?? ',';
}

function parseRows(text: string, delimiter: Delimiter): string[][] {
  return Papa.parse<string[]>(text, { delimiter }).data;
}

export interface CsvLayout {
  encoding: CsvEncoding;
  delimiter: Delimiter;
  rows: string[][];
}

/** Decodes and splits a delimited file, honouring explicit encoding and delimiter. */
export function readCsvRows(
  bytes: Uint8Array,
  options: Pick<ReadOptions, 'encoding' | 'delimiter'> = {},
): CsvLayout {
  const encoding = options.encoding ?? detectEncoding(bytes);
  const sep = stripSepLine(decodeText(bytes, encoding));
  const delimiter = options.delimiter ?? sep.delimiter ?? sniffDelimiter(sep.text);
  return { encoding, delimiter, rows: parseRows(sep.text, delimiter) };
}

export function readCsv(bytes: Uint8Array, options: ReadOptions = {}): SheetData {
  const { rows } = readCsvRows(bytes, options);
  const grid = rows.map((row) => row.map((text): Cell => ({ text, type: 's' })));
  // Papa leaves an empty last row for a final line break; buildSheet skips empty rows.
  return buildSheet(grid, options);
}
