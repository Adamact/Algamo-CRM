import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export type DpaState = 'not_applicable' | 'not_accepted' | 'accepted' | 'new_version';

/** `GET /settings/privacy/dpa` (#114). */
export interface DpaStatus {
  gdpr_role: 'controller_self' | 'customer_controller';
  current_version: string;
  accepted_version: string | null;
  accepted_at: string | null;
  accepted_by_name: string | null;
  signatory_title: string | null;
  state: DpaState;
}

function dpaKey(slug: string) {
  return ['org', slug, 'settings', 'privacy', 'dpa'] as const;
}

export function useDpa() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: dpaKey(organization.slug),
    queryFn: () => api<{ dpa: DpaStatus }>(orgPath(organization.slug, '/settings/privacy/dpa')),
    select: (data) => data.dpa,
  });
}

export function useSetDpa() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return (dpa: DpaStatus) => queryClient.setQueryData(dpaKey(organization.slug), { dpa });
}

/** Org admins only; `version` is the one the page showed (409 when it is not current). */
export function acceptDpa(
  slug: string,
  body: { version: string; signatory_title: string; has_authority: true },
): Promise<{ dpa: DpaStatus }> {
  return api(orgPath(slug, '/settings/privacy/dpa/accept'), { method: 'POST', json: body });
}
