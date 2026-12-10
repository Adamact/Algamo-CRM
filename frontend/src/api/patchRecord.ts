import { useQuery, useQueryClient } from '@tanstack/react-query';

import type { RecordRow } from '@/api/records';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** The Kunder entities with record pages and inline editing (#39). */
export const ENTITY_PATHS = { company: 'companies', person: 'people', deal: 'deals' } as const;

export type RecordEntity = keyof typeof ENTITY_PATHS;

export function isRecordEntity(value: string): value is RecordEntity {
  return Object.hasOwn(ENTITY_PATHS, value);
}

/**
 * Entities edited inline and in bulk in record tables: the record entities plus those
 * without a record page of their own, e.g. Motprestationer (#50).
 */
export const INLINE_PATHS = { ...ENTITY_PATHS, sponsor_obligation: 'obligations' } as const;

export type InlineEntity = keyof typeof INLINE_PATHS;

export function isInlineEntity(value: string): value is InlineEntity {
  return Object.hasOwn(INLINE_PATHS, value);
}

/** The record page's app URL, e.g. `/o/exempel/companies/c1`. */
export function recordUrl(slug: string, entity: RecordEntity, id: string): string {
  return orgPath(slug, `/${ENTITY_PATHS[entity]}/${encodeURIComponent(id)}`);
}

function apiPath(slug: string, entity: InlineEntity, id: string): string {
  return orgPath(slug, `/${INLINE_PATHS[entity]}/${encodeURIComponent(id)}`);
}

export interface FieldChange {
  field: string;
  /** The value the cell or field showed: a newer one on the server is a 409 conflict. */
  expected: unknown;
  value: unknown;
}

/** One record as its entity's API presents it (also from the Papperskorg). */
export async function fetchRecord(
  slug: string,
  entity: RecordEntity,
  id: string,
): Promise<RecordRow> {
  const body = await api<Record<string, RecordRow | string>>(apiPath(slug, entity, id));
  const row = body[entity] as RecordRow;
  // A merged record (#62) answers with the survivor's id next to it (#63's banner).
  return typeof body.redirect_to === 'string' ? { ...row, redirect_to: body.redirect_to } : row;
}

/**
 * Inline edit through the entity's own `PATCH` (#34, #36, #37), so validation and history
 * are the same as in the forms. `extra` carries e.g. `confirm_personal_number`.
 */
export async function patchRecord(
  slug: string,
  entity: InlineEntity,
  id: string,
  changes: FieldChange[],
  extra: Record<string, unknown> = {},
): Promise<RecordRow> {
  const body = await api<Record<string, RecordRow>>(apiPath(slug, entity, id), {
    method: 'PATCH',
    json: { changes, ...extra },
  });
  return body[entity] as RecordRow;
}

export function recordKey(slug: string, entity: InlineEntity, id: string) {
  return ['org', slug, 'record', entity, id] as const;
}

export function useRecord(entity: RecordEntity, id: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: recordKey(organization.slug, entity, id),
    queryFn: () => fetchRecord(organization.slug, entity, id),
    retry: false,
  });
}

/** After any change to a record: its page, the tables and its history. */
export function useRefreshRecord(entity: InlineEntity) {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return (id: string) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: recordKey(organization.slug, entity, id) }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records'] }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'timeline'] }),
    ]);
}
