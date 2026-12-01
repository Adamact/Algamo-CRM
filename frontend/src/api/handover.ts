import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** Överlämning (#31). */
export interface HandoverType {
  entity_type: string;
  /** Registry label key; `<label_key>.singular` in the catalog. */
  label_key: string;
  count: number;
  ids: string[];
}

export interface HandoverPreview {
  from_user_id: string;
  include_deleted: boolean;
  types: HandoverType[];
}

export interface HandoverResult {
  moved: number;
  skipped: number;
  counts: Record<string, number>;
  to_user_id: string;
}

export function fetchHandoverPreview(
  slug: string,
  userId: string,
  includeDeleted: boolean,
): Promise<HandoverPreview> {
  const query = includeDeleted ? '?include_deleted=true' : '';
  return api(orgPath(slug, `/handover/preview/${encodeURIComponent(userId)}${query}`));
}

export function handOver(
  slug: string,
  body: {
    from_user_id: string;
    to_user_id: string;
    records: Record<string, string[]>;
    include_deleted: boolean;
    note: string | null;
  },
): Promise<HandoverResult> {
  return api(orgPath(slug, '/handover'), { method: 'POST', json: body });
}
