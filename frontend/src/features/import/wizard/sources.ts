import type { ImportShape, ImportSource, NewImportSource } from '@/api/imports';
import type { PARSE_ERROR_KEYS } from '@/features/import/parse/parseClient';
import {
  type CsvEncoding,
  type Delimiter,
  type FileInspection,
  type FileKind,
  kindOf,
  type SheetData,
  type SheetInfo,
} from '@/features/import/parse/types';

export type SourceErrorKey =
  (typeof PARSE_ERROR_KEYS)[keyof typeof PARSE_ERROR_KEYS] | 'imports.upload.notSameFile';

/** How many rows of the sheet the preview shows. */
export const PREVIEW_ROWS = 10;
/** At most this many sources per batch (the API's limit too). */
export const MAX_SOURCES = 10;

/**
 * One source of the batch as the wizard holds it: a file (and sheet) with its read
 * options and what the parser returned. The rows stay in the browser; only the metadata
 * goes to the API.
 */
export interface SourceDraft {
  /** Client-side id (React key). */
  key: string;
  /** The saved `import_sources` row, once the batch exists. */
  saved: ImportSource | null;
  /** Null after a reload, until the user picks the same file again. */
  file: File | null;
  fileName: string;
  sizeBytes: number;
  sha256: string;
  kind: FileKind;
  sheets: SheetInfo[];
  detectedEncoding: CsvEncoding | null;
  detectedDelimiter: Delimiter | null;
  /** Workbooks only. */
  sheetName: string | null;
  /** `auto` uses the detected value. */
  encoding: CsvEncoding | 'auto';
  delimiter: Delimiter | 'auto';
  /** Null: the detected header row. */
  headerRowIndex: number | null;
  shape: ImportShape;
  data: SheetData | null;
  reading: boolean;
  /** A problem with this source (unreadable file, not the same file, …). */
  errorKey: SourceErrorKey | null;
}

let nextKey = 0;

export function newKey(): string {
  nextKey += 1;
  return `source-${nextKey}`;
}

/** A draft for a newly added file (or another sheet of it). */
export function draftFromInspection(
  file: File,
  inspection: FileInspection,
  shape: ImportShape,
  sheetName: string | null,
): SourceDraft {
  return {
    key: newKey(),
    saved: null,
    file,
    fileName: file.name,
    sizeBytes: inspection.sizeBytes,
    sha256: inspection.sha256,
    kind: inspection.kind,
    sheets: inspection.sheets,
    detectedEncoding: inspection.detectedEncoding ?? null,
    detectedDelimiter: inspection.detectedDelimiter ?? null,
    sheetName: inspection.kind === 'csv' ? null : sheetName,
    encoding: 'auto',
    delimiter: 'auto',
    headerRowIndex: null,
    shape,
    data: null,
    reading: true,
    errorKey: null,
  };
}

function isEncoding(value: string | null): value is CsvEncoding {
  return value === 'utf-8' || value === 'utf-16le' || value === 'windows-1252';
}

function isDelimiter(value: string | null): value is Delimiter {
  return value === ',' || value === ';' || value === '\t' || value === '|';
}

/** A saved source after a reload: its options are known, its file is not. */
export function draftFromSaved(source: ImportSource): SourceDraft {
  const kind: FileKind = kindOf(source.file_name) ?? (source.sheet_name ? 'xlsx' : 'csv');
  return {
    key: newKey(),
    saved: source,
    file: null,
    fileName: source.file_name,
    sizeBytes: source.file_size_bytes,
    sha256: source.file_sha256,
    kind,
    sheets: [],
    detectedEncoding: null,
    detectedDelimiter: null,
    sheetName: source.sheet_name,
    encoding: isEncoding(source.encoding) ? source.encoding : 'auto',
    delimiter: isDelimiter(source.delimiter) ? source.delimiter : 'auto',
    headerRowIndex: source.header_row_index,
    shape: source.shape,
    data: null,
    reading: false,
    errorKey: null,
  };
}

/** The same file and sheet is in the batch once only (also a unique index in the API). */
export function sourceIdentity(source: Pick<SourceDraft, 'sha256' | 'sheetName'>): string {
  return `${source.sha256}|${source.sheetName ?? ''}`;
}

export function isDuplicate(
  sources: readonly SourceDraft[],
  candidate: Pick<SourceDraft, 'sha256' | 'sheetName'>,
  exceptKey?: string,
): boolean {
  const identity = sourceIdentity(candidate);
  return sources.some((source) => source.key !== exceptKey && sourceIdentity(source) === identity);
}

/** The encoding and delimiter actually used (CSV only). */
export function effectiveEncoding(source: SourceDraft): CsvEncoding | null {
  if (source.kind !== 'csv') return null;
  return source.encoding === 'auto' ? source.detectedEncoding : source.encoding;
}

export function effectiveDelimiter(source: SourceDraft): Delimiter | null {
  if (source.kind !== 'csv') return null;
  return source.delimiter === 'auto' ? source.detectedDelimiter : source.delimiter;
}

/** Ready for "Nästa": read, with rows, and no problem. */
export function isReady(source: SourceDraft): boolean {
  return (
    source.file !== null &&
    !source.reading &&
    source.errorKey === null &&
    source.data !== null &&
    source.data.rows.length > 0 &&
    // The rows after a broken quote are not the file's rows: fix the file first (#288).
    !source.data.warnings.some((warning) => warning.code === 'unclosed_quote')
  );
}

/** What the API stores for a source: file metadata and read options, never cells. */
export function sourceMetadata(source: SourceDraft): NewImportSource {
  return {
    file_name: source.fileName,
    sheet_name: source.sheetName,
    file_size_bytes: source.sizeBytes,
    file_sha256: source.sha256,
    row_count: source.data?.rows.length ?? 0,
    header_row_index: source.data?.headerRowIndex ?? source.headerRowIndex ?? 0,
    encoding: effectiveEncoding(source),
    delimiter: effectiveDelimiter(source),
    shape: source.shape,
  };
}

export type SourceChange =
  | { kind: 'add'; source: SourceDraft; metadata: NewImportSource }
  | { kind: 'replace'; source: SourceDraft; metadata: NewImportSource; sourceId: string }
  | {
      kind: 'update';
      source: SourceDraft;
      sourceId: string;
      patch: Partial<Pick<NewImportSource, 'header_row_index' | 'shape' | 'row_count'>>;
    }
  | { kind: 'delete'; sourceId: string };

/**
 * The calls that bring the saved sources in line with the drafts: deletes first (the
 * API refuses the same file and sheet twice), then replacements (a changed sheet,
 * encoding or delimiter cannot be patched), updates and additions.
 */
export function planSourceChanges(
  drafts: readonly SourceDraft[],
  removedIds: readonly string[],
): SourceChange[] {
  const changes: SourceChange[] = removedIds.map((sourceId) => ({ kind: 'delete', sourceId }));
  const later: SourceChange[] = [];
  for (const source of drafts) {
    const metadata = sourceMetadata(source);
    const saved = source.saved;
    if (!saved) {
      later.push({ kind: 'add', source, metadata });
      continue;
    }
    if (
      saved.sheet_name !== metadata.sheet_name ||
      saved.encoding !== metadata.encoding ||
      saved.delimiter !== metadata.delimiter
    ) {
      changes.push({ kind: 'delete', sourceId: saved.id });
      later.push({ kind: 'replace', source, metadata, sourceId: saved.id });
      continue;
    }
    const patch: Partial<Pick<NewImportSource, 'header_row_index' | 'shape' | 'row_count'>> = {};
    if (saved.header_row_index !== metadata.header_row_index) {
      patch.header_row_index = metadata.header_row_index;
    }
    if (saved.shape !== metadata.shape) patch.shape = metadata.shape;
    if (saved.row_count !== metadata.row_count) patch.row_count = metadata.row_count;
    if (Object.keys(patch).length > 0) {
      later.push({ kind: 'update', source, sourceId: saved.id, patch });
    }
  }
  return [...changes, ...later];
}

/** Distinct files among the sources (two sheets of one workbook are one file). */
export function fileCount(sources: readonly SourceDraft[]): number {
  return new Set(sources.map((source) => source.sha256)).size;
}
