import { readCsv, readCsvRows } from './csv';
import {
  acceptFile,
  type FileInspection,
  type FileKind,
  type ReadOptions,
  type SheetData,
} from './types';
import { listSheets, readSheetFromWorkbook, readWorkbook } from './xlsx';
import { checkZipSizes } from './zipGuard';

/**
 * The parser's core, shared by the worker and the tests: plain functions over a file's
 * name and bytes. Nothing here touches the network or browser storage.
 */

async function sha256(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes as Uint8Array<ArrayBuffer>);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function workbookOf(kind: FileKind, bytes: Uint8Array) {
  if (kind === 'xlsx') checkZipSizes(bytes);
  return readWorkbook(bytes);
}

function baseName(name: string): string {
  return name.replace(/\.[^.]*$/, '').normalize('NFC');
}

export { acceptFile };

export async function inspectBytes(name: string, bytes: Uint8Array): Promise<FileInspection> {
  const kind = acceptFile(name, bytes.byteLength);
  const common = { kind, sizeBytes: bytes.byteLength, sha256: await sha256(bytes) };
  if (kind === 'csv') {
    const { encoding, delimiter, rows } = readCsvRows(bytes);
    const filled = rows.filter((row) => !(row.length === 1 && row[0] === '')).length;
    return {
      ...common,
      sheets: [{ name: baseName(name), hidden: false, rowCountEstimate: filled }],
      detectedEncoding: encoding,
      detectedDelimiter: delimiter,
    };
  }
  return { ...common, sheets: listSheets(workbookOf(kind, bytes)) };
}

export function readSheetBytes(
  name: string,
  bytes: Uint8Array,
  options: ReadOptions = {},
): SheetData {
  const kind = acceptFile(name, bytes.byteLength);
  if (kind === 'csv') return readCsv(bytes, options);
  return readSheetFromWorkbook(workbookOf(kind, bytes), options);
}
