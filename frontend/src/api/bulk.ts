import { api } from '@/lib/api';
import type { FilterItem } from '@/lib/filters';
import { orgPath } from '@/org/useOrg';

/** The most records one bulk action may touch (the API refuses more). */
export const BULK_MAX = 2000;

export type BulkEntity = 'company' | 'person' | 'deal' | 'sponsor_obligation';

export type BulkAction =
  | 'set_owner'
  | 'set_status'
  | 'add_tags'
  | 'remove_tags'
  | 'move_stage'
  | 'delete'
  | 'restore_values';

/** Either the ticked rows, or everything the table's search and filters match. */
export type BulkSelection =
  { ids: string[] } | { filter_snapshot: { search: string; filters: FilterItem[] } };

export interface BulkUndo {
  entity_type: BulkEntity;
  items: Record<string, unknown>[];
}

export interface BulkResult {
  matched: number;
  updated: number;
  skipped: number;
  undo: BulkUndo | null;
}

/** `POST /records/{entity}/bulk` (#44): one transaction, all or nothing. */
export function runBulk(
  slug: string,
  entity: BulkEntity,
  action: BulkAction,
  selection: BulkSelection | null,
  params: Record<string, unknown> = {},
): Promise<BulkResult> {
  return api(orgPath(slug, `/records/${encodeURIComponent(entity)}/bulk`), {
    method: 'POST',
    json: selection ? { selection, action, params } : { action, params },
  });
}

/** "Ångra": the undo items back as `restore_values`. */
export function undoBulk(slug: string, undo: BulkUndo): Promise<BulkResult> {
  return runBulk(slug, undo.entity_type, 'restore_values', null, { items: undo.items });
}
