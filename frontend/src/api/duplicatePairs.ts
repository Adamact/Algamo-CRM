import { useInfiniteQuery, useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** The Dubbletter page (#63): likely duplicate pairs and "Inte dubbletter". */

export type PairEntity = 'company' | 'person';
export type PairReasonKind = 'domain' | 'phone' | 'linkedin_url' | 'name';

export interface PairRecord {
  id: string;
  name: string | null;
  deleted: boolean;
  created_at: string;
  owner_name: string | null;
  // Companies
  org_number?: string | null;
  domain?: string | null;
  city?: string | null;
  // Contacts
  email?: string | null;
  company_name?: string | null;
  job_title?: string | null;
}

export interface PairReason {
  kind: PairReasonKind;
  /** Name similarity, 0–1, for `name` only. */
  score?: number;
}

export interface DuplicatePair {
  a: PairRecord;
  b: PairRecord;
  reasons: PairReason[];
  strength: 'strong' | 'weak';
}

export interface PairPage {
  pairs: DuplicatePair[];
  total: number;
  next_cursor: string | null;
}

export interface Dismissal {
  id: string;
  entity_type: PairEntity;
  record_a_id: string;
  record_b_id: string;
  dismissed_at: string;
  dismissed_by_name: string | null;
  revoked_at: string | null;
  a?: PairRecord | null;
  b?: PairRecord | null;
}

export function duplicatePairsKey(slug: string) {
  return ['org', slug, 'duplicate-pairs'] as const;
}

export function fetchPairs(slug: string, entity: PairEntity, cursor?: string): Promise<PairPage> {
  const params = new URLSearchParams({ entity_type: entity });
  if (cursor) params.set('cursor', cursor);
  return api(`${orgPath(slug, '/duplicate-pairs')}?${params}`);
}

export function useDuplicatePairs(entity: PairEntity) {
  const { organization } = useOrg();
  return useInfiniteQuery({
    queryKey: [...duplicatePairsKey(organization.slug), 'pairs', entity],
    queryFn: ({ pageParam }) => fetchPairs(organization.slug, entity, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}

export function usePairCounts() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...duplicatePairsKey(organization.slug), 'counts'],
    queryFn: () =>
      api<{ counts: Record<PairEntity, number> }>(
        orgPath(organization.slug, '/duplicate-pairs/counts'),
      ),
    select: (data) => data.counts,
  });
}

export function useDismissals(entity: PairEntity, enabled: boolean) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...duplicatePairsKey(organization.slug), 'dismissals', entity],
    queryFn: () =>
      api<{ dismissals: Dismissal[] }>(
        `${orgPath(organization.slug, '/duplicate-pairs/dismissals')}?entity_type=${entity}`,
      ),
    select: (data) => data.dismissals,
    enabled,
  });
}

export function dismissPair(
  slug: string,
  entity: PairEntity,
  a: string,
  b: string,
): Promise<{ dismissal: Dismissal }> {
  return api(orgPath(slug, '/duplicate-pairs/dismissals'), {
    method: 'POST',
    json: { entity_type: entity, record_a_id: a, record_b_id: b },
  });
}

export function revokeDismissal(slug: string, id: string): Promise<{ dismissal: Dismissal }> {
  return api(orgPath(slug, `/duplicate-pairs/dismissals/${encodeURIComponent(id)}/revoke`), {
    method: 'POST',
  });
}
