import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

export interface TrashItem {
  id: string;
  entity_type: string;
  /** Registry label key; `<label_key>.singular` / `.definite` in the catalog. */
  label_key: string;
  name: string;
  deleted_at: string;
  /** Set when the record was merged into another one (#62); restore = undo merge. */
  merged_into_id?: string | null;
  deleted_by: { id: string; name: string; active: boolean } | null;
}

export interface TrashPage {
  items: TrashItem[];
  next_cursor: string | null;
}

export interface TrashQuery {
  types?: string[];
  q?: string;
  deletedBy?: string;
  cursor?: string | null;
}

export interface RestoreFailure {
  id: string;
  code: 'forbidden' | 'restore_conflict' | 'needs_parent_restore' | string;
  field?: string | null;
  field_label_key?: string | null;
  active_id?: string | null;
  parent_type?: string;
  parent_id?: string;
  parent_name?: string;
}

export interface RestoreResult {
  restored: string[];
  failed: RestoreFailure[];
}

function apiPath(slug: string, path: string): string {
  // orgPath gives `/o/<slug>…`; the API lives under /api.
  return orgPath(slug, path);
}

export function fetchTrash(slug: string, query: TrashQuery = {}): Promise<TrashPage> {
  const params = new URLSearchParams();
  for (const type of query.types ?? []) params.append('types', type);
  if (query.q?.trim()) params.set('q', query.q.trim());
  if (query.deletedBy) params.set('deleted_by', query.deletedBy);
  if (query.cursor) params.set('cursor', query.cursor);
  const search = params.toString();
  return api<TrashPage>(`${apiPath(slug, '/trash')}${search ? `?${search}` : ''}`);
}

export function deleteRecords(
  slug: string,
  entityType: string,
  ids: string[],
): Promise<{ deleted: number }> {
  return api(apiPath(slug, `/records/${encodeURIComponent(entityType)}/delete`), {
    method: 'POST',
    json: { ids },
  });
}

/**
 * Restore records. `restoreParents`: undefined asks (409 needs_parent_restore when a
 * parent is in the Papperskorg), true restores the parents too, false only these.
 */
export function restoreRecords(
  slug: string,
  entityType: string,
  ids: string[],
  restoreParents?: boolean,
): Promise<RestoreResult> {
  return api(apiPath(slug, `/records/${encodeURIComponent(entityType)}/restore`), {
    method: 'POST',
    json: restoreParents === undefined ? { ids } : { ids, restore_parents: restoreParents },
  });
}
