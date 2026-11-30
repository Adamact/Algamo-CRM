import type { TimelineActor } from '@/api/timeline';
import { api, ApiError } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** The same shape as the timeline's: "System", "(inaktiv)" and "Tidigare medlem". */
export type AuditActor = TimelineActor;

export interface AuditTarget {
  type: string;
  id: string | null;
  /** Registry label key; `<label_key>.singular` in the catalog. */
  label_key: string | null;
  name: string | null;
  /** exists: link; deleted: in the Papperskorg; missing: gone; unknown: not a registered type. */
  state: 'exists' | 'deleted' | 'missing' | 'unknown';
  href: string | null;
}

export interface AuditItem {
  kind: 'audit' | 'record';
  id: string;
  occurred_at: string;
  actor: AuditActor;
  /** An audit action key, or for record rows created/updated/deleted/restored/erased. */
  action: string;
  target: AuditTarget | null;
  outcome: 'success' | 'denied' | 'error';
  metadata: Record<string, unknown>;
  request?: { method: string | null; route: string | null; status_code: number | null };
  fields?: { field: string; label_key: string | null }[];
}

export interface AuditPage {
  items: AuditItem[];
  next_cursor: string | null;
}

export interface AuditFilter {
  from: string;
  to: string;
  actor: string;
  actions: string[];
  includeRequests: boolean;
  includeRecordEvents: boolean;
}

export const EMPTY_FILTER: AuditFilter = {
  from: '',
  to: '',
  actor: '',
  actions: [],
  includeRequests: false,
  includeRecordEvents: false,
};

function params(filter: AuditFilter): URLSearchParams {
  const search = new URLSearchParams();
  if (filter.from) search.set('from', filter.from);
  if (filter.to) search.set('to', filter.to);
  if (filter.actor) search.set('actor', filter.actor);
  for (const action of filter.actions) search.append('actions', action);
  if (filter.includeRequests) search.set('include_requests', 'true');
  if (filter.includeRecordEvents) search.set('include_record_events', 'true');
  return search;
}

export function fetchAuditLog(
  slug: string,
  filter: AuditFilter,
  cursor: string | null,
): Promise<AuditPage> {
  const search = params(filter);
  if (cursor) search.set('cursor', cursor);
  const query = search.toString();
  return api<AuditPage>(`${orgPath(slug, '/audit-log')}${query ? `?${query}` : ''}`);
}

export interface AuditExport {
  blob: Blob;
  filename: string;
  rows: number;
  truncated: boolean;
}

/** The CSV export (POST: it writes an `audit.exported` row). */
export async function exportAuditLog(slug: string, filter: AuditFilter): Promise<AuditExport> {
  const response = await fetch(`/api${orgPath(slug, '/audit-log/export.csv')}`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-CRM-Request': '1' },
    body: JSON.stringify({
      from: filter.from || null,
      to: filter.to || null,
      actor: filter.actor || null,
      actions: filter.actions,
      include_requests: filter.includeRequests,
      include_record_events: filter.includeRecordEvents,
    }),
  });
  if (!response.ok) {
    let code = 'http_error';
    try {
      const body = (await response.json()) as { error?: { code?: string } };
      code = body.error?.code ?? code;
    } catch {
      // Not JSON.
    }
    throw new ApiError(response.status, code, response.headers.get('X-Request-ID'));
  }
  const disposition = response.headers.get('Content-Disposition') ?? '';
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? 'granskningslogg.csv';
  return {
    blob: await response.blob(),
    filename,
    rows: Number(response.headers.get('X-CRM-Export-Rows') ?? 0),
    truncated: response.headers.get('X-CRM-Export-Truncated') === 'true',
  };
}
