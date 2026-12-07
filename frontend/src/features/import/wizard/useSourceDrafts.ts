import { useCallback, useRef, useState } from 'react';

import type { ImportShape } from '@/api/imports';
import { PARSE_ERROR_KEYS } from '@/features/import/parse/parseClient';
import { ParseError, type ReadOptions, type SheetInfo } from '@/features/import/parse/types';

import { getParseClient } from './parseClientInstance';
import {
  draftFromInspection,
  isDuplicate,
  MAX_SOURCES,
  PREVIEW_ROWS,
  type SourceDraft,
} from './sources';
import type { SourceOptions } from './SourceCard';

/** A page-level notice: why a file was not added. */
export type UploadNoticeKey =
  | (typeof PARSE_ERROR_KEYS)[keyof typeof PARSE_ERROR_KEYS]
  | 'imports.errors.sourceDuplicate'
  | 'imports.errors.tooManySources';

/** Enough rows to show the header row and the rows under it, even a few rows down. */
const PREVIEW_READ_ROWS = PREVIEW_ROWS + 30;

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function parseErrorKey(error: unknown) {
  return error instanceof ParseError ? PARSE_ERROR_KEYS[error.code] : PARSE_ERROR_KEYS.unreadable;
}

function nextSheet(
  sources: readonly SourceDraft[],
  sha256: string,
  sheets: readonly SheetInfo[],
): string | null {
  const used = new Set(
    sources.filter((source) => source.sha256 === sha256).map((source) => source.sheetName),
  );
  const free = sheets.filter((sheet) => !used.has(sheet.name));
  return (free.find((sheet) => !sheet.hidden) ?? free[0])?.name ?? null;
}

/**
 * The wizard's sources and the parser calls behind them. Files are read in the worker;
 * a newer read of a source wins over an older one still running.
 */
export function useSourceDrafts(initial: () => SourceDraft[]) {
  const [sources, setSourcesState] = useState<SourceDraft[]>(initial);
  const [removedIds, setRemovedIds] = useState<string[]>([]);
  const [notice, setNotice] = useState<UploadNoticeKey | null>(null);
  const current = useRef<SourceDraft[]>(sources);
  const generation = useRef(new Map<string, number>());

  const setSources = useCallback((update: (sources: SourceDraft[]) => SourceDraft[]) => {
    current.current = update(current.current);
    setSourcesState(current.current);
  }, []);

  const patch = useCallback(
    (key: string, values: Partial<SourceDraft>) =>
      setSources((list) =>
        list.map((source) => (source.key === key ? { ...source, ...values } : source)),
      ),
    [setSources],
  );

  const read = useCallback(
    async (key: string) => {
      const source = current.current.find((item) => item.key === key);
      if (!source?.file) return;
      const run = (generation.current.get(key) ?? 0) + 1;
      generation.current.set(key, run);
      patch(key, { reading: true, errorKey: null });
      const options: ReadOptions = { previewRows: PREVIEW_READ_ROWS };
      if (source.sheetName) options.sheetName = source.sheetName;
      if (source.headerRowIndex !== null) options.headerRowIndex = source.headerRowIndex;
      if (source.encoding !== 'auto') options.encoding = source.encoding;
      if (source.delimiter !== 'auto') options.delimiter = source.delimiter;
      try {
        const data = await getParseClient().readSheet(source.file, options);
        if (generation.current.get(key) !== run) return;
        patch(key, { data, reading: false });
      } catch (error) {
        if (isAbort(error) || generation.current.get(key) !== run) return;
        patch(key, { data: null, reading: false, errorKey: parseErrorKey(error) });
      }
    },
    [patch],
  );

  const addFiles = useCallback(
    async (files: readonly File[], shape: ImportShape) => {
      setNotice(null);
      for (const file of files) {
        if (current.current.length >= MAX_SOURCES) {
          setNotice('imports.errors.tooManySources');
          return;
        }
        let inspection;
        try {
          inspection = await getParseClient().inspectFile(file);
        } catch (error) {
          if (!isAbort(error)) setNotice(parseErrorKey(error));
          continue;
        }
        const sheetName =
          inspection.kind === 'csv'
            ? null
            : nextSheet(current.current, inspection.sha256, inspection.sheets);
        const draft = draftFromInspection(file, inspection, shape, sheetName);
        if (
          (inspection.kind !== 'csv' && sheetName === null) ||
          isDuplicate(current.current, draft)
        ) {
          setNotice('imports.errors.sourceDuplicate');
          continue;
        }
        setSources((list) => [...list, draft]);
        void read(draft.key);
      }
    },
    [read, setSources],
  );

  const addSheet = useCallback(
    (key: string) => {
      setNotice(null);
      const source = current.current.find((item) => item.key === key);
      if (!source?.file) return;
      if (current.current.length >= MAX_SOURCES) {
        setNotice('imports.errors.tooManySources');
        return;
      }
      const sheetName = nextSheet(current.current, source.sha256, source.sheets);
      if (sheetName === null) {
        setNotice('imports.errors.sourceDuplicate');
        return;
      }
      const draft: SourceDraft = {
        ...source,
        ...draftFromInspection(
          source.file,
          {
            kind: source.kind,
            sizeBytes: source.sizeBytes,
            sha256: source.sha256,
            sheets: source.sheets,
          },
          source.shape,
          sheetName,
        ),
      };
      setSources((list) => {
        const index = list.findIndex((item) => item.key === key);
        return [...list.slice(0, index + 1), draft, ...list.slice(index + 1)];
      });
      void read(draft.key);
    },
    [read, setSources],
  );

  const change = useCallback(
    (key: string, options: SourceOptions) => {
      setNotice(null);
      const source = current.current.find((item) => item.key === key);
      if (!source) return;
      const next = { ...source, ...options };
      // Another sheet has its own header row: detect it again.
      if (options.sheetName !== undefined && options.sheetName !== source.sheetName) {
        if (isDuplicate(current.current, next, key)) {
          setNotice('imports.errors.sourceDuplicate');
          return;
        }
        next.headerRowIndex = null;
      }
      patch(key, next);
      const rereads: (keyof SourceOptions)[] = [
        'sheetName',
        'encoding',
        'delimiter',
        'headerRowIndex',
      ];
      if (rereads.some((option) => options[option] !== undefined)) void read(key);
    },
    [patch, read],
  );

  const remove = useCallback(
    (key: string) => {
      setNotice(null);
      const source = current.current.find((item) => item.key === key);
      generation.current.delete(key);
      if (source?.saved) setRemovedIds((ids) => [...ids, source.saved?.id ?? '']);
      setSources((list) => list.filter((item) => item.key !== key));
    },
    [setSources],
  );

  /**
   * After a reload: the user picks the file again. It must be the same file (same
   * SHA-256); then every source of that file gets it back and is read with its saved
   * options.
   */
  const reselect = useCallback(
    async (key: string, file: File) => {
      const source = current.current.find((item) => item.key === key);
      if (!source) return;
      let inspection;
      try {
        inspection = await getParseClient().inspectFile(file);
      } catch (error) {
        if (!isAbort(error)) patch(key, { errorKey: parseErrorKey(error) });
        return;
      }
      if (inspection.sha256 !== source.sha256) {
        patch(key, { errorKey: 'imports.upload.notSameFile' });
        return;
      }
      const keys = current.current
        .filter((item) => item.file === null && item.sha256 === inspection.sha256)
        .map((item) => item.key);
      setSources((list) =>
        list.map((item) => {
          if (!keys.includes(item.key)) return item;
          const detectedEncoding = inspection.detectedEncoding ?? null;
          const detectedDelimiter = inspection.detectedDelimiter ?? null;
          return {
            ...item,
            file,
            kind: inspection.kind,
            sheets: inspection.sheets,
            detectedEncoding,
            detectedDelimiter,
            // The saved value, shown as "Automatisk" when it is what was detected.
            encoding: item.encoding === detectedEncoding ? 'auto' : item.encoding,
            delimiter: item.delimiter === detectedDelimiter ? 'auto' : item.delimiter,
            errorKey: null,
          };
        }),
      );
      for (const sourceKey of keys) void read(sourceKey);
    },
    [patch, read, setSources],
  );

  const markSaved = useCallback(
    (saved: Map<string, SourceDraft['saved']>) => {
      setRemovedIds([]);
      setSources((list) =>
        list.map((item) =>
          saved.has(item.key) ? { ...item, saved: saved.get(item.key) ?? null } : item,
        ),
      );
    },
    [setSources],
  );

  return {
    sources,
    removedIds,
    notice,
    addFiles,
    addSheet,
    change,
    remove,
    reselect,
    markSaved,
  };
}
