import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { StagedRow, StagedRowFilter } from '@/api/imports';
import { createQueryClient } from '@/lib/queryClient';

import { STAGED_ROWS_PAGE_SIZE, useStagedRows } from './useStagedRows';

const TOTAL = 20_000;

function stagedRow(number: number): StagedRow {
  return {
    id: `r${number}`,
    batch_id: 'b1',
    source_id: 's1',
    source_row_number: number,
    entity_type: 'company',
    group_key: `g${number}`,
    values: { name: `Företag ${number}` },
    issues: [],
    status: 'valid',
    planned_action: null,
    updated_at: '2026-12-08T10:00:00Z',
  };
}

/** A server with 20 000 staged rows: answers each keyset page, never more than asked. */
function server() {
  const fetchMock = vi.fn(async (url: string) => {
    const query = new URL(url, 'http://test').searchParams;
    const limit = Number(query.get('limit'));
    const after = query.get('after');
    const start = after ? Number(after) : 0;
    const end = Math.min(TOTAL, start + limit);
    const rows = Array.from({ length: end - start }, (_, i) => stagedRow(start + i + 2));
    return Response.json({ rows, next: end < TOTAL ? String(end) : null });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={createQueryClient()}>{children}</QueryClientProvider>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('useStagedRows (#58)', () => {
  it('fetches one keyset page at a time, never the whole batch', async () => {
    const fetchMock = server();
    const filter: StagedRowFilter = { entity_type: 'company', status: 'error' };
    const { result } = renderHook(() => useStagedRows('exempel', 'b1', filter), { wrapper });

    await waitFor(() => expect(result.current.rows).toHaveLength(STAGED_ROWS_PAGE_SIZE));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const first = new URL(String(fetchMock.mock.calls[0]?.[0]), 'http://test');
    expect(first.pathname).toBe('/api/o/exempel/imports/b1/rows');
    expect(Object.fromEntries(first.searchParams)).toEqual({
      entity_type: 'company',
      status: 'error',
      limit: String(STAGED_ROWS_PAGE_SIZE),
    });
    expect(result.current.hasNextPage).toBe(true);

    await act(() => result.current.fetchNextPage());
    await waitFor(() => expect(result.current.rows).toHaveLength(2 * STAGED_ROWS_PAGE_SIZE));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const second = new URL(String(fetchMock.mock.calls[1]?.[0]), 'http://test');
    expect(second.searchParams.get('after')).toBe(String(STAGED_ROWS_PAGE_SIZE));
    expect(STAGED_ROWS_PAGE_SIZE).toBeLessThan(TOTAL);
  });

  it('replaces an edited row in place without refetching', async () => {
    const fetchMock = server();
    const { result } = renderHook(() => useStagedRows('exempel', 'b1', {}), { wrapper });
    await waitFor(() => expect(result.current.rows).toHaveLength(STAGED_ROWS_PAGE_SIZE));

    act(() => result.current.replaceRow({ ...stagedRow(5), values: { name: 'Ändrat AB' } }));
    await waitFor(() => expect(result.current.rows[3]?.values.name).toBe('Ändrat AB'));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
