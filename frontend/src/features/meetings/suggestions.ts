import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import { api } from '@/lib/api';
import { localizeNamed } from '@/lib/systemValues';
import { orgPath, useOrg } from '@/org/useOrg';

/**
 * "Möte bokat" (#128): calendar sync suggests moving a deal to the booked-meeting stage.
 * `kind` is `suggestion` (pending: Flytta / Ignorera) or `cancelled` (the meeting of a move
 * was cancelled; the deal stays, a member presses OK).
 */
export interface StageSuggestion {
  id: string;
  kind: 'suggestion' | 'cancelled' | 'decided';
  status: 'pending' | 'accepted' | 'dismissed' | 'expired';
  reason: 'auto' | 'already_moved' | 'meeting_cancelled' | null;
  meeting_starts_at: string;
  meeting_cancelled_at: string | null;
  deal: { id: string; name: string };
  stage: { id: string; name: string; system_key: string | null };
  /** Who the meeting was with; null when nobody of the deal is matched any more. */
  contact: { id: string; name: string | null } | null;
}

export const stageSuggestionsKey = (slug: string) => ['org', slug, 'stage-suggestions'] as const;

/** What members still have to see: pending suggestions and cancelled meetings' notices. */
export function useStageSuggestions(dealId?: string) {
  const { organization } = useOrg();
  const { t } = useTranslation();
  const slug = organization.slug;
  // The stage in the reader's language (#134).
  const select = useCallback(
    (data: { suggestions: StageSuggestion[] }) =>
      data.suggestions.map((s) => ({ ...s, stage: localizeNamed(t, s.stage) })),
    [t],
  );
  return useQuery({
    queryKey: [...stageSuggestionsKey(slug), dealId ?? 'all'],
    queryFn: () => {
      const params = new URLSearchParams();
      if (dealId) params.set('deal_id', dealId);
      const query = params.toString();
      return api<{ suggestions: StageSuggestion[] }>(
        orgPath(slug, `/stage-suggestions${query ? `?${query}` : ''}`),
      );
    },
    select,
  });
}

/** "Flytta" or "Ignorera" (OK on a notice); afterwards the deal, boards and lists refresh. */
export function useDecideSuggestion() {
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: 'accept' | 'dismiss' }) =>
      api<StageSuggestion>(orgPath(slug, `/stage-suggestions/${id}/${action}`), {
        method: 'POST',
      }),
    onSettled: (_data, _error, { action }) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: stageSuggestionsKey(slug) }),
        queryClient.invalidateQueries({ queryKey: ['org', slug, 'timeline'] }),
        ...(action === 'accept'
          ? [
              queryClient.invalidateQueries({ queryKey: ['org', slug, 'record'] }),
              queryClient.invalidateQueries({ queryKey: ['org', slug, 'records'] }),
              queryClient.invalidateQueries({ queryKey: ['org', slug, 'deals'] }),
              queryClient.invalidateQueries({ queryKey: ['org', slug, 'deals-board'] }),
              queryClient.invalidateQueries({ queryKey: ['org', slug, 'follow-ups'] }),
            ]
          : []),
      ]),
  });
}
