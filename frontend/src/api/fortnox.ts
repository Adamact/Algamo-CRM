import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** Älgamo's Fortnox connection (#129), read only. Never a token. */
export interface FortnoxConnection {
  status: 'not_connected' | 'active' | 'auth_failed' | 'disconnected';
  /** Whether the server has FORTNOX_CLIENT_ID and FORTNOX_CLIENT_SECRET. */
  configured: boolean;
  company_name: string | null;
  organization_number: string | null;
  connected_at: string | null;
  connected_by_user_id: string | null;
  last_refreshed_at: string | null;
  /** No refresh has succeeded for 7 days. */
  refresh_stale: boolean;
  last_error: string | null;
  scopes: string[];
}

/** The `integrations` settings section: which integrations the organization may use. */
export interface IntegrationSettings {
  fortnox_enabled: boolean;
}

const BASE = '/integrations/fortnox';

export function fortnoxKey(slug: string) {
  return ['org', slug, 'integrations', 'fortnox'] as const;
}

export function integrationSettingsKey(slug: string) {
  return ['org', slug, 'settings', 'sections', 'integrations'] as const;
}

/** Whether Fortnox is turned on for the organization (by the platform admin). */
export function useIntegrationSettings(slug: string) {
  return useQuery({
    queryKey: integrationSettingsKey(slug),
    queryFn: () => api<IntegrationSettings>(orgPath(slug, '/settings/sections/integrations')),
    staleTime: 5 * 60_000,
  });
}

export function useFortnoxConnection() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: fortnoxKey(organization.slug),
    queryFn: () => api<FortnoxConnection>(orgPath(organization.slug, BASE)),
  });
}

export function useSetFortnoxConnection() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return (value: FortnoxConnection) =>
    queryClient.setQueryData(fortnoxKey(organization.slug), value);
}

/** "Anslut Fortnox" is a full-page navigation: the server answers 302 to Fortnox. */
export function fortnoxConnectUrl(slug: string): string {
  return `/api${orgPath(slug, `${BASE}/connect`)}`;
}

export function disconnectFortnox(slug: string): Promise<FortnoxConnection> {
  return api<FortnoxConnection>(orgPath(slug, `${BASE}/disconnect`), { method: 'POST' });
}
