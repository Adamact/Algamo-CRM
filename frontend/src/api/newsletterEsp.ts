import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** What the last sync did (#141): counts, short problem codes, or the failure's code. */
export interface EspSyncResult {
  upserted?: number;
  added_to_segments?: number;
  removed?: number;
  deleted?: number;
  skipped_suppressed?: number;
  audience?: number;
  segments?: number;
  problems?: string[];
  error?: string;
}

/** The organization's ESP connection (#141, #142). Never the API key: only its hint. */
export interface EspConnection {
  provider: string;
  /** "…ab12": the last characters of the stored key. */
  api_key_hint: string;
  audience_list_id: string;
  audience_list_name: string | null;
  status: 'active' | 'error' | 'disconnected';
  last_error: string | null;
  last_sync_at: string | null;
  last_sync_result: EspSyncResult | null;
  /** "Synka nu" or a change asked for a sync the worker has not run yet. */
  sync_requested: boolean;
  connected_at: string | null;
  webhook_registered: boolean;
  webhook_registered_at: string | null;
  last_webhook_at: string | null;
  last_reconciled_at: string | null;
  last_reconcile_result: Record<string, number | string> | null;
  /** "Webhooks verkar inte komma fram" (#142). */
  webhook_warning: boolean;
}

/** A segment (#141): a shared people view, synced to its own ESP list. */
export interface NewsletterSegment {
  id: string;
  name: string;
  saved_view_id: string;
  saved_view_name: string | null;
  esp_list_id: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface EspOverview {
  connection: EspConnection | null;
  providers: string[];
  segments: NewsletterSegment[];
}

// `type`s, not interfaces: they are sent as JSON bodies.
export type EspConnectionInput = {
  provider?: string;
  /** Left out to keep the stored key. */
  api_key?: string;
  audience_list_id?: string;
  audience_list_name?: string;
};

export type SegmentInput = {
  name: string;
  saved_view_id: string;
  is_active?: boolean;
};

/** The org's slug is part of every key, so another organization's data is never shown. */
export function espKey(slug: string) {
  return ['org', slug, 'settings', 'newsletter', 'esp'] as const;
}

/** Polls every 2 seconds while a sync is waiting to run (#146). */
export function useEspOverview() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: espKey(organization.slug),
    queryFn: () => api<EspOverview>(orgPath(organization.slug, '/settings/newsletter/esp')),
    refetchInterval: (query) => (query.state.data?.connection?.sync_requested ? 2000 : false),
  });
}

export function useRefreshEsp() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: espKey(organization.slug) });
}

/** Stores the answer without the key that was sent: the cache never holds it. */
export function useSetEspOverview() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return (overview: EspOverview) => queryClient.setQueryData(espKey(organization.slug), overview);
}

const BASE = '/settings/newsletter/esp';

export function saveEspConnection(slug: string, input: EspConnectionInput) {
  return api<EspOverview>(orgPath(slug, BASE), { method: 'PUT', json: input });
}

export function disconnectEsp(slug: string) {
  return api<{ pending_erasures: number }>(orgPath(slug, BASE), { method: 'DELETE' });
}

export function testEsp(slug: string) {
  return api<{ ok: boolean; code: string | null }>(orgPath(slug, `${BASE}/test`), {
    method: 'POST',
  });
}

export function syncEsp(slug: string) {
  return api<{ requested: boolean }>(orgPath(slug, `${BASE}/sync`), { method: 'POST' });
}

export function registerEspWebhook(slug: string, rotate = false) {
  return api<EspOverview>(orgPath(slug, `${BASE}/webhook${rotate ? '/rotate' : ''}`), {
    method: 'POST',
  });
}

const SEGMENTS = '/settings/newsletter/segments';

export function createSegment(slug: string, input: SegmentInput) {
  return api<{ segment: NewsletterSegment }>(orgPath(slug, SEGMENTS), {
    method: 'POST',
    json: input,
  });
}

export function updateSegment(slug: string, id: string, input: Partial<SegmentInput>) {
  return api<{ segment: NewsletterSegment }>(
    orgPath(slug, `${SEGMENTS}/${encodeURIComponent(id)}`),
    { method: 'PATCH', json: input },
  );
}

export function deleteSegment(slug: string, id: string) {
  return api<void>(orgPath(slug, `${SEGMENTS}/${encodeURIComponent(id)}`), {
    method: 'DELETE',
  });
}
