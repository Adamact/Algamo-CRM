import { useState } from 'react';

import type { BulkSelection } from '@/api/bulk';
import type { RecordRow } from '@/api/records';
import type { FilterItem } from '@/lib/filters';

/**
 * The record table's bulk selection (#44): ticked rows, or every row the search and
 * filters match ("Markera alla {n} som matchar"). The selection belongs to one search and
 * set of filters; changing either starts with nothing selected.
 */
export function useBulkSelection(
  rows: RecordRow[],
  total: number,
  search: string,
  filters: FilterItem[],
  enabled: boolean,
) {
  const key = JSON.stringify([search, filters]);
  const [state, setState] = useState<{ key: string; ids: Set<string>; all: boolean }>(() => ({
    key,
    ids: new Set(),
    all: false,
  }));
  const current = enabled && state.key === key ? state : null;
  const ids = current?.ids ?? new Set<string>();
  const all = current?.all ?? false;
  const pageSelected = rows.length > 0 && (all || rows.every((row) => ids.has(row.id)));

  function set(next: Set<string>, everything = false) {
    setState({ key, ids: next, all: everything });
  }

  const selection: BulkSelection = all
    ? { filter_snapshot: { search, filters } }
    : { ids: [...ids] };

  return {
    count: all ? total : ids.size,
    allMatching: all,
    pageSelected,
    selection,
    /** The pipelines of the ticked rows (deals); null when "alla som matchar". */
    pipelineIds: all
      ? null
      : rows.filter((row) => ids.has(row.id)).map((row) => String(row.pipeline_id ?? '')),
    isSelected: (id: string) => all || ids.has(id),
    toggleRow(id: string) {
      const next = new Set(all ? rows.map((row) => row.id) : ids);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      set(next);
    },
    togglePage() {
      set(pageSelected ? new Set() : new Set(rows.map((row) => row.id)));
    },
    selectAllMatching() {
      set(new Set(rows.map((row) => row.id)), true);
    },
    clear() {
      set(new Set());
    },
  };
}
