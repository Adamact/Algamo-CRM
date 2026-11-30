import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { useOrg } from '@/org/useOrg';

export type FieldType =
  'text' | 'select' | 'user' | 'date' | 'money' | 'boolean' | 'longtext' | 'relation' | 'json';

export interface FieldMeta {
  type: FieldType;
  /** Catalogue key of the field label. */
  label_key: string;
  /** Select options: value -> catalogue key of its label. */
  options: Record<string, string> | null;
}

export interface EntityMeta {
  entity_type: string;
  singular_key: string;
  definite_key: string;
  href_template: string;
  ownable: string | null;
  fields: Record<string, FieldMeta>;
}

/** The server's entity registry (labels and field types); static, fetched once. */
export function useEntityMeta() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'meta', 'entities'],
    queryFn: () =>
      api<{ entities: EntityMeta[] }>(`/o/${encodeURIComponent(organization.slug)}/meta/entities`),
    staleTime: Infinity,
    select: (data) => new Map(data.entities.map((entity) => [entity.entity_type, entity])),
  });
}
