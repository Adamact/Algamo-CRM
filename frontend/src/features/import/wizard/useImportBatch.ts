import { useQuery } from '@tanstack/react-query';

import {
  addImportSource,
  createImportBatch,
  deleteImportSource,
  fetchImportBatch,
  type ImportBatch,
  type ImportBatchDetail,
  type ImportSource,
  renameImportBatch,
  updateImportSource,
} from '@/api/imports';
import { ApiError } from '@/lib/api';

import { planSourceChanges, type SourceDraft } from './sources';

export function importBatchKey(slug: string, batchId: string) {
  return ['org', slug, 'imports', batchId] as const;
}

/** `GET /imports/{id}`: the batch and its sources (a 404 is an answer, not retried). */
export function useImportBatchQuery(
  slug: string,
  batchId: string | null,
  enabled: boolean,
  /** Poll (ms) while this returns a number: "Analysera" in the worker (#59). */
  pollWhile?: (detail: ImportBatchDetail | undefined) => number | false,
) {
  return useQuery({
    queryKey: importBatchKey(slug, batchId ?? ''),
    queryFn: () => fetchImportBatch(slug, batchId ?? ''),
    enabled: enabled && batchId !== null,
    refetchInterval: pollWhile ? (query) => pollWhile(query.state.data) : false,
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
  });
}

export interface SavedBatch {
  batch: ImportBatch;
  /** The saved source of each draft, by draft key. */
  saved: Map<string, ImportSource>;
}

/**
 * "Nästa": creates the batch on the first save (or renames it), then brings its sources
 * in line with the drafts. Metadata only: file name, size, SHA-256, sheet, header row,
 * encoding, delimiter, shape and row count. No cell ever leaves the browser here.
 */
export async function saveBatch(
  slug: string,
  batch: ImportBatch | null,
  name: string,
  drafts: readonly SourceDraft[],
  removedIds: readonly string[],
  onBatchCreated: (batch: ImportBatch) => void,
): Promise<SavedBatch> {
  let current = batch;
  if (!current) {
    current = await createImportBatch(slug, name);
    onBatchCreated(current);
  } else if (name.trim() && name.trim() !== current.name) {
    current = await renameImportBatch(slug, current.id, name.trim());
  }
  const saved = new Map<string, ImportSource>();
  for (const change of planSourceChanges(drafts, removedIds)) {
    if (change.kind === 'delete') {
      await deleteImportSource(slug, current.id, change.sourceId);
    } else if (change.kind === 'update') {
      saved.set(
        change.source.key,
        await updateImportSource(slug, current.id, change.sourceId, change.patch),
      );
    } else {
      saved.set(change.source.key, await addImportSource(slug, current.id, change.metadata));
    }
  }
  return { batch: current, saved };
}
