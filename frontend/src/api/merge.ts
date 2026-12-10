import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** Merging two records (#62) and undoing it, as the Dubbletter page (#63) uses it. */

export type MergeEntity = 'company' | 'person';

export interface MergePreview {
  entity_type: MergeEntity;
  default_survivor_id: string;
  /** Column names whose values differ: one radio per field in the dialog. */
  differing_fields: string[];
  /** Per record: `table.column` → how many related rows point at it. */
  impact: Record<string, Record<string, number>>;
  updated_at: Record<string, string>;
}

export type MergeRequest = {
  entity_type: MergeEntity;
  survivor_id: string;
  merged_id: string;
  field_choices: Record<string, 'survivor' | 'merged'>;
  expected_updated_at: Record<string, string>;
  confirm_different_org_numbers?: boolean;
};

export interface MergeResult {
  operation_id: string;
  survivor_id: string;
  merged_id: string;
  moved: number;
}

export interface MergeOperation {
  id: string;
  merged_id: string;
  merged_name: string | null;
  performed_at: string;
  performed_by_name: string | null;
  undone_at: string | null;
  undo_until: string;
  may_undo: boolean;
}

export interface UndoPlan {
  operation_id: string;
  entity_type: MergeEntity;
  survivor_id: string;
  merged_id: string;
  relations_back: Record<string, number>;
  relations_staying: Record<string, number>;
  field_conflicts: string[];
  key_conflicts: string[];
}

export function fetchMergePreview(
  slug: string,
  entity: MergeEntity,
  a: string,
  b: string,
): Promise<MergePreview> {
  return api(
    orgPath(slug, `/merge/preview/${entity}/${encodeURIComponent(a)}/${encodeURIComponent(b)}`),
  );
}

export function mergeRecords(slug: string, body: MergeRequest): Promise<MergeResult> {
  return api(orgPath(slug, '/merge'), { method: 'POST', json: body });
}

export function mergeOperationsKey(slug: string, entity: MergeEntity, id: string) {
  return ['org', slug, 'merge-operations', entity, id] as const;
}

export function fetchMergeOperations(
  slug: string,
  entity: MergeEntity,
  id: string,
): Promise<{ operations: MergeOperation[] }> {
  return api(orgPath(slug, `/merge/operations/${entity}/${encodeURIComponent(id)}`));
}

export function useMergeOperations(entity: MergeEntity, id: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: mergeOperationsKey(organization.slug, entity, id),
    queryFn: () => fetchMergeOperations(organization.slug, entity, id),
    select: (data) => data.operations,
  });
}

export function fetchUndoPlan(slug: string, operationId: string): Promise<UndoPlan> {
  return api(orgPath(slug, `/merge/${encodeURIComponent(operationId)}/undo-preview`));
}

export function undoMerge(slug: string, operationId: string): Promise<UndoPlan> {
  return api(orgPath(slug, `/merge/${encodeURIComponent(operationId)}/undo`), {
    method: 'POST',
  });
}

/** How many related rows a record has, over every relation. */
export function relationTotal(counts: Record<string, number> | undefined): number {
  return Object.values(counts ?? {}).reduce((sum, n) => sum + n, 0);
}
