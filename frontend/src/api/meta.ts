import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import type { FilterKind } from '@/lib/filters';
import { useOrg } from '@/org/useOrg';

export type FieldType =
  | 'text'
  | 'select'
  | 'user'
  | 'date'
  | 'money'
  | 'money_minor'
  | 'boolean'
  | 'longtext'
  | 'relation'
  | 'json'
  | 'tags';

export interface FieldMeta {
  type: FieldType;
  /** Catalogue key of the field label. */
  label_key: string;
  /** Fixed select options: value -> catalogue key of its label. */
  options: Record<string, string> | null;
  /** A select whose options are the organization's own (`field_options`, #35). */
  org_options?: { object_type: string; field_key: string } | null;
  /** For org options: value -> the organization's current label. */
  option_labels?: Record<string, string>;
}

export interface EntityMeta {
  entity_type: string;
  singular_key: string;
  definite_key: string;
  href_template: string;
  ownable: string | null;
  fields: Record<string, FieldMeta>;
}

/** One option in a field list: fixed (`label_key`) or the organization's own (`label`). */
export interface FieldOption {
  value: string;
  label_key?: string;
  label?: string;
  color?: string | null;
  is_default?: boolean;
  is_active: boolean;
}

/** A field of `GET /meta/{entity_type}`, for tables, editors, record pages and imports. */
export interface EntityField {
  name: string;
  type: FieldType;
  label_key: string;
  group_key: string | null;
  editor: string | null;
  sortable: boolean;
  filterable: boolean;
  editable: boolean;
  default_visible: boolean;
  width: number | null;
  computed: boolean;
  options: FieldOption[] | null;
  /** Which filter operators apply (#38); null: not filterable. */
  filter_kind?: FilterKind | null;
  /** A relation field's target entity type. */
  relation_to?: string | null;
}

export interface EntityFields {
  entity_type: string;
  singular_key: string;
  definite_key: string;
  href_template: string;
  ownable: string | null;
  fields: EntityField[];
}

/** One entity's field list with this organization's option lists (#35). */
export function useEntityFields(entityType: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'meta', 'fields', entityType],
    queryFn: () =>
      api<EntityFields>(
        `/o/${encodeURIComponent(organization.slug)}/meta/${encodeURIComponent(entityType)}`,
      ),
    staleTime: 5 * 60_000,
  });
}

/** The server's entity registry (labels and field types); fetched once per session. */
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
