import {
  type InfiniteData,
  type QueryClient,
  useInfiniteQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useCallback, useMemo } from 'react';

import {
  fetchStagedRows,
  type StagedRow,
  type StagedRowFilter,
  type StagedRowPage,
} from '@/api/imports';

/** Rows per request: a few screens of the grid, never the whole batch (up to 20 000). */
export const STAGED_ROWS_PAGE_SIZE = 200;

/**
 * Not under `importBatchKey`: refreshing the batch's counts after an edit must not refetch
 * every loaded page of rows.
 */
export function stagedRowsKey(slug: string, batchId: string) {
  return ['org', slug, 'import-rows', batchId] as const;
}

/** Refetch every filter's rows of the batch (after a bulk action or new staging). */
export function invalidateStagedRows(client: QueryClient, slug: string, batchId: string) {
  return client.invalidateQueries({ queryKey: stagedRowsKey(slug, batchId) });
}

/**
 * The staged rows of a batch for one filter, keyset-paged (#54): pages load as the grid
 * scrolls towards the end of what it has (`fetchNextPage`).
 */
export function useStagedRows(slug: string, batchId: string, filter: StagedRowFilter) {
  const client = useQueryClient();
  const queryKey = useMemo(
    () => [...stagedRowsKey(slug, batchId), filter] as const,
    [slug, batchId, filter],
  );
  const query = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) =>
      fetchStagedRows(slug, batchId, filter, pageParam, STAGED_ROWS_PAGE_SIZE),
    initialPageParam: null as string | null,
    getNextPageParam: (page: StagedRowPage) => page.next,
  });
  const rows = useMemo(() => query.data?.pages.flatMap((page) => page.rows) ?? [], [query.data]);

  /** Put the server's copy of an edited row in place, wherever it is loaded. */
  const replaceRow = useCallback(
    (updated: StagedRow) => {
      client.setQueriesData<InfiniteData<StagedRowPage>>(
        { queryKey: stagedRowsKey(slug, batchId) },
        (data) =>
          data && {
            ...data,
            pages: data.pages.map((page) => ({
              ...page,
              rows: page.rows.map((row) => (row.id === updated.id ? updated : row)),
            })),
          },
      );
    },
    [client, slug, batchId],
  );

  return {
    rows,
    isPending: query.isPending,
    isError: query.isError,
    error: query.error,
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: query.fetchNextPage,
    replaceRow,
  };
}
