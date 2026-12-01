import type { ComponentType } from 'react';

import type { Deal } from '@/api/deals';

/**
 * Extra card fields per pipeline kind (#45), e.g. Paket and Säsong on sponsorship
 * pipelines (#49): `registerCardField('sponsorship', PackageChip)`.
 */
export type CardField = ComponentType<{ deal: Deal }>;

const fields = new Map<string, CardField[]>();

export function registerCardField(kind: string, field: CardField): () => void {
  fields.set(kind, [...(fields.get(kind) ?? []), field]);
  return () =>
    fields.set(
      kind,
      (fields.get(kind) ?? []).filter((f) => f !== field),
    );
}

export function cardFieldsFor(kind: string): CardField[] {
  return fields.get(kind) ?? [];
}
