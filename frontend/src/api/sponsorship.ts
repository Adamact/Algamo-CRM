import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** Sponsorship packages and deal contributions (#49). */

export interface Obligation {
  id: string;
  type: string;
  description: string;
  due_offset_days?: number;
}

export interface SponsorshipPackage {
  id: string;
  name: string;
  description: string | null;
  min_amount_minor: number | null;
  default_obligations: Obligation[];
  position: number;
  is_active: boolean;
}

// Type aliases, not interfaces: the API client takes them as JSON bodies.
export type PackageInput = {
  name?: string;
  description?: string | null;
  min_amount_minor?: number | null;
  default_obligations?: Obligation[];
  is_active?: boolean;
};

export type ContributionType = 'money' | 'product' | 'service' | 'discount';
export const CONTRIBUTION_TYPES: ContributionType[] = ['money', 'product', 'service', 'discount'];

export interface Contribution {
  id: string;
  deal_id: string;
  type: ContributionType;
  description: string;
  estimated_value_minor: number | null;
  status: 'promised' | 'received';
  received_at: string | null;
  position: number;
}

export type ContributionInput = {
  type?: ContributionType;
  description?: string;
  estimated_value_minor?: number | null;
  status?: 'promised' | 'received';
  received_at?: string | null;
};

export function packagesKey(slug: string) {
  return ['org', slug, 'sponsorship-packages'] as const;
}

export function contributionsKey(slug: string, dealId: string) {
  return ['org', slug, 'deals', dealId, 'contributions'] as const;
}

export function usePackages(enabled = true) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: packagesKey(organization.slug),
    queryFn: () =>
      api<{ packages: SponsorshipPackage[] }>(orgPath(organization.slug, '/sponsorship-packages')),
    select: (data) => data.packages,
    enabled,
  });
}

export function createPackage(slug: string, body: PackageInput) {
  return api<{ package: SponsorshipPackage }>(orgPath(slug, '/sponsorship-packages'), {
    method: 'POST',
    json: body,
  });
}

export function updatePackage(slug: string, id: string, body: PackageInput) {
  return api<{ package: SponsorshipPackage }>(orgPath(slug, `/sponsorship-packages/${id}`), {
    method: 'PATCH',
    json: body,
  });
}

export function deletePackage(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/sponsorship-packages/${id}`), { method: 'DELETE' });
}

export function reorderPackages(slug: string, ids: string[]) {
  return api<{ packages: SponsorshipPackage[] }>(orgPath(slug, '/sponsorship-packages/reorder'), {
    method: 'POST',
    json: { ids },
  });
}

export function useContributions(dealId: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: contributionsKey(organization.slug, dealId),
    queryFn: () =>
      api<{ contributions: Contribution[] }>(
        orgPath(organization.slug, `/deals/${dealId}/contributions`),
      ),
    select: (data) => data.contributions,
  });
}

function contributionPath(slug: string, dealId: string, rest = '') {
  return orgPath(slug, `/deals/${dealId}/contributions${rest}`);
}

export function createContribution(slug: string, dealId: string, body: ContributionInput) {
  return api<{ contribution: Contribution }>(contributionPath(slug, dealId), {
    method: 'POST',
    json: body,
  });
}

export function updateContribution(
  slug: string,
  dealId: string,
  id: string,
  body: ContributionInput,
) {
  return api<{ contribution: Contribution }>(contributionPath(slug, dealId, `/${id}`), {
    method: 'PATCH',
    json: body,
  });
}

export function deleteContribution(slug: string, dealId: string, id: string): Promise<void> {
  return api(contributionPath(slug, dealId, `/${id}`), { method: 'DELETE' });
}

export function restoreContribution(slug: string, dealId: string, id: string) {
  return api<{ contribution: Contribution }>(contributionPath(slug, dealId, `/${id}/restore`), {
    method: 'POST',
  });
}
