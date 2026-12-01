import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { api, ApiError } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export type DuplicateEntity = 'company' | 'person';
export type DuplicateStrength = 'hard' | 'strong' | 'soft';
export type DuplicateReason = 'org_number' | 'domain' | 'name' | 'email' | 'mobile_phone' | 'phone';

/** A likely duplicate (#42) from `GET /duplicates/{entity}` or a 409 on create. */
export interface DuplicateCandidate {
  id: string;
  entity_type: DuplicateEntity;
  name: string | null;
  company: { id: string; name: string | null } | null;
  deleted: boolean;
  deleted_at: string | null;
  reasons: DuplicateReason[];
  strength: DuplicateStrength;
  score: number;
}

export type DuplicateQuery = Record<string, string | string[] | null | undefined>;

/** `value`, once it has stopped changing for `delay` ms. */
export function useDebounced<T>(value: T, delay = 400): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

function search(query: DuplicateQuery): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item && item.trim()) params.append(key, item.trim());
    }
  }
  return params.toString();
}

/** The live check while a create form is filled in (debounced 400 ms). */
export function useDuplicateCandidates(
  entity: DuplicateEntity,
  query: DuplicateQuery,
  enabled = true,
) {
  const { organization } = useOrg();
  const params = useDebounced(search(query));
  return useQuery({
    queryKey: ['org', organization.slug, 'duplicates', entity, params],
    queryFn: () =>
      api<{ candidates: DuplicateCandidate[] }>(
        orgPath(organization.slug, `/duplicates/${entity}?${params}`),
      ),
    select: (data) => data.candidates,
    enabled: enabled && params !== '',
    placeholderData: keepPreviousData,
    staleTime: 10_000,
  });
}

/** The candidates a 409 on create carries (`duplicate_candidates`, `org_number_taken`, …). */
export function candidatesOf(error: unknown): DuplicateCandidate[] {
  if (!(error instanceof ApiError)) return [];
  const candidates = error.details.candidates;
  return Array.isArray(candidates) ? (candidates as DuplicateCandidate[]) : [];
}

/** Live and server candidates together, each once, the server's first. */
export function mergeCandidates(
  ...lists: (DuplicateCandidate[] | undefined)[]
): DuplicateCandidate[] {
  const seen = new Map<string, DuplicateCandidate>();
  for (const list of lists) for (const c of list ?? []) if (!seen.has(c.id)) seen.set(c.id, c);
  return [...seen.values()];
}
