import { useQuery } from '@tanstack/react-query';
import { createContext, useContext } from 'react';

import { api } from '@/lib/api';

export interface Organization {
  id: string;
  name: string;
  slug: string;
  kind: string;
  locale: string;
  time_zone: string;
  currency: string;
  accent_color: string;
  /** Offboarding (#118): read-only until this date, then deleted. */
  offboarding_scheduled_at?: string | null;
}

export interface OrgContextValue {
  organization: Organization;
  membership: { role: string; title: string | null };
  /** What the caller may do here (see `usePermission`). */
  permissions: string[];
  /** Set when the platform admin works here through a support grant (#33). */
  support?: { level: 'read_only' | 'read_write'; expires_at: string } | null;
}

export interface MyOrganization {
  id: string;
  name: string;
  slug: string;
  role: string;
  status: 'active' | 'deactivated';
}

/** An organization the platform admin has active support access to (#33). */
export interface SupportOrganization {
  id: string;
  name: string;
  slug: string;
  level: 'read_only' | 'read_write';
  expires_at: string;
}

export interface MyOrganizations {
  organizations: MyOrganization[];
  last_active_organization_id: string | null;
  /** Only for the platform admin; empty otherwise. */
  support?: SupportOrganization[];
}

/** `GET /api/o/{slug}/context`. 404 and 403 are answers, not retried. */
export function useOrgContextQuery(slug: string) {
  return useQuery({
    queryKey: ['org', slug, 'context'],
    queryFn: () => api<OrgContextValue>(`/o/${encodeURIComponent(slug)}/context`),
  });
}

export function useMyOrganizations() {
  return useQuery({
    queryKey: ['me', 'organizations'],
    queryFn: () => api<MyOrganizations>('/me/organizations'),
  });
}

export const OrgReactContext = createContext<OrgContextValue | null>(null);

/** The current organization; only inside `/o/:orgSlug/...` (OrgLayout). */
export function useOrg(): OrgContextValue {
  const value = useContext(OrgReactContext);
  if (!value) throw new Error('useOrg() is only available inside OrgLayout');
  return value;
}

/** `/o/<slug><path>`, e.g. `orgPath('algamo', '/companies')`. */
export function orgPath(slug: string, path = ''): string {
  return `/o/${encodeURIComponent(slug)}${path}`;
}

const collator = new Intl.Collator('sv');

/**
 * Where `/` goes: the last active organization if that membership is still active,
 * otherwise the first active one by Swedish name order; null without any.
 */
export function startOrganization(data: MyOrganizations): MyOrganization | null {
  const active = data.organizations.filter((org) => org.status === 'active');
  const last = active.find((org) => org.id === data.last_active_organization_id);
  if (last) return last;
  return [...active].sort((a, b) => collator.compare(a.name, b.name))[0] ?? null;
}
