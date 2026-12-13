import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import type { Deal, Stage } from '@/api/deals';
import { api } from '@/lib/api';
import { encodeFilters, type FilterItem } from '@/lib/filters';
import { localizeNamed } from '@/lib/systemValues';
import { orgPath, useOrg } from '@/org/useOrg';

/** The deals kanban (#45): `GET /deals/board` and `GET /deals/board/columns/{stage_id}`. */

export interface BoardColumn {
  stage: Omit<Stage, 'position'>;
  count: number;
  /** The Årsvärde in the pipeline's currency (öre). */
  annualized_minor: number;
  /** Deals in another currency: counted, not summed. */
  other_currency: number;
  cards: Deal[];
  next_cursor: string | null;
}

export interface Board {
  pipeline: {
    id: string;
    name: string;
    kind: 'sales' | 'sponsorship';
    currency: string;
    system_key?: string | null;
  } | null;
  show_closed: boolean;
  closed_days: number;
  columns: BoardColumn[];
}

export interface BoardQuery {
  pipelineId: string | null;
  search: string;
  filters: FilterItem[];
  showClosed: boolean;
}

/** Under the deals key, so every deal change (useRefreshDeals) refreshes the board too. */
export function boardKey(slug: string, query: BoardQuery) {
  return [
    'org',
    slug,
    'deals',
    'board',
    query.pipelineId,
    query.search.trim(),
    encodeFilters(query.filters),
    query.showClosed,
  ] as const;
}

function filterParams(query: Pick<BoardQuery, 'search' | 'filters'>): URLSearchParams {
  const params = new URLSearchParams();
  if (query.search.trim()) params.set('search', query.search.trim());
  if (query.filters.length) params.set('filters', encodeFilters(query.filters));
  return params;
}

export function useDealsBoard(query: BoardQuery) {
  const { organization } = useOrg();
  const { t } = useTranslation();
  // Seeded pipeline and stage names in the UI language (#134).
  const select = useCallback(
    (board: Board): Board => ({
      ...board,
      pipeline: board.pipeline && localizeNamed(t, board.pipeline),
      columns: board.columns.map((c) => ({ ...c, stage: localizeNamed(t, c.stage) })),
    }),
    [t],
  );
  return useQuery({
    queryKey: boardKey(organization.slug, query),
    queryFn: () => {
      const params = filterParams(query);
      if (query.pipelineId) params.set('pipeline_id', query.pipelineId);
      if (query.showClosed) params.set('show_closed', 'true');
      const encoded = params.toString();
      const suffix = encoded ? `?${encoded}` : '';
      return api<Board>(orgPath(organization.slug, `/deals/board${suffix}`));
    },
    placeholderData: keepPreviousData,
    select,
  });
}

export function fetchColumnPage(
  slug: string,
  stageId: string,
  cursor: string,
  query: Pick<BoardQuery, 'search' | 'filters'>,
): Promise<{ cards: Deal[]; next_cursor: string | null }> {
  const params = filterParams(query);
  params.set('cursor', cursor);
  return api(orgPath(slug, `/deals/board/columns/${stageId}?${params.toString()}`));
}
