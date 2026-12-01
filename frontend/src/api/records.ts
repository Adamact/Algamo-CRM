import { keepPreviousData, useInfiniteQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { encodeFilters, encodeSort, type FilterItem, type SortItem } from '@/lib/filters';
import { orgPath, useOrg } from '@/org/useOrg';

/** A row as the entity's own API presents it (companies, people, deals). */
export type RecordRow = { id: string } & Record<string, unknown>;

export interface RecordPage {
  rows: RecordRow[];
  next_cursor: string | null;
  total_count: number;
}

export interface RecordQuery {
  search: string;
  filters: FilterItem[];
  sorts: SortItem[];
}

export const RECORD_PAGE_SIZE = 50;

export function recordsKey(slug: string, entityType: string) {
  return ['org', slug, 'records', entityType] as const;
}

/** `GET /records/{entity_type}` page by page (keyset cursor). */
export function useRecords(entityType: string, query: RecordQuery, enabled = true) {
  const { organization } = useOrg();
  return useInfiniteQuery({
    queryKey: [...recordsKey(organization.slug, entityType), query],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: String(RECORD_PAGE_SIZE) });
      if (query.search.trim()) params.set('search', query.search.trim());
      if (query.filters.length) params.set('filters', encodeFilters(query.filters));
      if (query.sorts.length) params.set('sort', encodeSort(query.sorts));
      if (pageParam) params.set('cursor', pageParam);
      return api<RecordPage>(
        orgPath(
          organization.slug,
          `/records/${encodeURIComponent(entityType)}?${params.toString()}`,
        ),
      );
    },
    getNextPageParam: (last) => last.next_cursor,
    // Keep the table on screen while a new search, filter or sort loads.
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useRefreshRecords(entityType: string) {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () =>
    queryClient.invalidateQueries({ queryKey: recordsKey(organization.slug, entityType) });
}
