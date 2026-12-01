import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** Sponsor return obligations (Motprestationer, #50). */

export type ObligationType =
  'logo_placement' | 'social_media_post' | 'event' | 'website_logo' | 'other';
export type ObligationStatus = 'planned' | 'in_progress' | 'delivered' | 'cancelled';

export const OBLIGATION_TYPES: ObligationType[] = [
  'logo_placement',
  'social_media_post',
  'event',
  'website_logo',
  'other',
];

export interface Obligation {
  id: string;
  name: string;
  description: string;
  type: ObligationType;
  status: ObligationStatus;
  due_date: string | null;
  overdue: boolean;
  delivered_at: string | null;
  evidence_url: string | null;
  notes: string | null;
  deal_id: string;
  season: string | null;
  responsible_user_id: string | null;
  owner: { id: string; name: string; active: boolean; read_only: boolean } | null;
  updated_at: string;
}

// A type alias, not an interface: the API client takes it as a JSON body.
export type ObligationInput = {
  type: ObligationType;
  description: string;
  due_date?: string | null;
  evidence_url?: string | null;
};

export function dealObligationsKey(slug: string, dealId: string) {
  return ['org', slug, 'deals', dealId, 'obligations'] as const;
}

export function useDealObligations(dealId: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: dealObligationsKey(organization.slug, dealId),
    queryFn: () =>
      api<{ obligations: Obligation[]; default_season_start: string }>(
        orgPath(organization.slug, `/deals/${dealId}/obligations`),
      ),
  });
}

export function createObligation(slug: string, dealId: string, body: ObligationInput) {
  return api<{ sponsor_obligation: Obligation }>(orgPath(slug, `/deals/${dealId}/obligations`), {
    method: 'POST',
    json: body,
  });
}

export function createFromPackage(slug: string, dealId: string, seasonStart: string) {
  return api<{ created: Obligation[]; obligations: Obligation[] }>(
    orgPath(slug, `/deals/${dealId}/obligations/from-package`),
    { method: 'POST', json: { season_start: seasonStart } },
  );
}

export function deleteObligation(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/obligations/${id}`), { method: 'DELETE' });
}
