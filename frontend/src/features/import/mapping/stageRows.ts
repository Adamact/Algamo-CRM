import {
  type ImportShape,
  type ImportTargets,
  stageImportRows,
  updateImportSource,
} from '@/api/imports';
import type { SheetData } from '@/features/import/parse/types';

import { buildStagedRows, chunkRows, columnMappingJson, type SourceMapping } from './sourceMapping';

export interface SourceToStage {
  sourceId: string;
  shape: ImportShape;
  data: SheetData;
  mapping: SourceMapping;
  targets: ImportTargets;
}

export interface StageProgress {
  done: number;
  total: number;
}

/**
 * "Nästa: Granska" (#57): save each source's `column_mapping`, then stage its mapped
 * columns in chunks (chunk 0 replaces what the source had staged before). Only the
 * mapped columns are part of any request.
 */
export async function stageSources(
  slug: string,
  batchId: string,
  sources: readonly SourceToStage[],
  onProgress: (progress: StageProgress) => void,
): Promise<void> {
  const total = sources.reduce((sum, source) => sum + source.data.rows.length, 0);
  let done = 0;
  onProgress({ done, total });
  for (const source of sources) {
    await updateImportSource(slug, batchId, source.sourceId, {
      column_mapping: columnMappingJson(source.mapping, source.shape),
      row_count: source.data.rows.length,
    });
    const chunks = chunkRows(buildStagedRows(source.data, source.mapping, source.targets));
    // An empty source still clears what an earlier mapping staged.
    if (chunks.length === 0) chunks.push([]);
    for (const [index, rows] of chunks.entries()) {
      await stageImportRows(slug, batchId, source.sourceId, index, rows);
      done += rows.length;
      onProgress({ done, total });
    }
  }
}
