import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** An outgoing webhook (#137). The secret is never part of it. */
export interface WebhookEndpoint {
  id: string;
  name: string;
  url: string;
  event_types: string[];
  is_active: boolean;
  /** Why it is off: the admin turned it off, or 20 deliveries in a row failed. */
  disabled_reason: 'manual' | 'consecutive_failures' | null;
  consecutive_failures: number;
  gdpr_confirmed_at: string;
  created_at: string;
  updated_at: string;
}

export type WebhookInput = {
  name: string;
  url: string;
  event_types: string[];
};

export type WebhookCreateInput = WebhookInput & { gdpr_confirmed: boolean };

export interface WebhookWithSecret {
  endpoint: WebhookEndpoint;
  secret: string;
}

export const DELIVERY_STATUSES = ['pending', 'succeeded', 'failed', 'dead'] as const;
export type DeliveryStatus = (typeof DELIVERY_STATUSES)[number];

export interface WebhookDelivery {
  id: string;
  event_id: string;
  event_type: string;
  entity_type: string | null;
  entity_id: string | null;
  attempt: number;
  status: DeliveryStatus;
  next_attempt_at: string | null;
  response_status: number | null;
  /** The first 500 characters of the receiver's answer, or why it was not sent. */
  response_snippet: string | null;
  created_at: string;
  delivered_at: string | null;
}

const BASE = '/settings/webhooks';

export function webhooksKey(slug: string) {
  return ['org', slug, 'settings', 'webhooks'] as const;
}

export function useWebhooks() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: webhooksKey(organization.slug),
    queryFn: () =>
      api<{ endpoints: WebhookEndpoint[]; event_types: string[] }>(
        orgPath(organization.slug, BASE),
      ),
  });
}

export function useRefreshWebhooks() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: webhooksKey(organization.slug) });
}

export function useWebhookDeliveries(endpointId: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...webhooksKey(organization.slug), endpointId, 'deliveries'],
    queryFn: () =>
      api<{ deliveries: WebhookDelivery[] }>(
        orgPath(organization.slug, `${BASE}/${encodeURIComponent(endpointId)}/deliveries`),
      ),
    select: (data) => data.deliveries,
  });
}

export function createWebhook(slug: string, input: WebhookCreateInput): Promise<WebhookWithSecret> {
  return api(orgPath(slug, BASE), { method: 'POST', json: input });
}

export function updateWebhook(
  slug: string,
  id: string,
  changes: Partial<WebhookInput> & { is_active?: boolean },
): Promise<{ endpoint: WebhookEndpoint }> {
  return api(orgPath(slug, `${BASE}/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: changes,
  });
}

export function deleteWebhook(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `${BASE}/${encodeURIComponent(id)}`), { method: 'DELETE' });
}

export function testWebhook(slug: string, id: string): Promise<{ delivery_id: string }> {
  return api(orgPath(slug, `${BASE}/${encodeURIComponent(id)}/test`), { method: 'POST' });
}

export function retryWebhookDelivery(
  slug: string,
  deliveryId: string,
): Promise<{ delivery: WebhookDelivery }> {
  return api(orgPath(slug, `${BASE}/deliveries/${encodeURIComponent(deliveryId)}/retry`), {
    method: 'POST',
  });
}
