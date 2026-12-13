import { useQuery } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import { api } from '@/lib/api';
import type { FilterKind } from '@/lib/filters';
import { localizeOption, systemLabel } from '@/lib/systemValues';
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
  /** `custom_fields` (#47): every custom field of the organization, also inactive ones. */
  custom?: Record<string, { label: string; type: string }>;
  /** Catalogue key of the field label. */
  label_key: string;
  /** Fixed select options: value -> catalogue key of its label. */
  options: Record<string, string> | null;
  /** A select whose options are the organization's own (`field_options`, #35). */
  org_options?: { object_type: string; field_key: string } | null;
  /** For org options: value -> the organization's current label. */
  option_labels?: Record<string, string>;
  /** Org options a template seeded and nobody renamed (#134): value -> `system_key`. */
  option_system_keys?: Record<string, string>;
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
  /** Seeded by a template and not renamed (#134): shown as `systemValues.<key>`. */
  system_key?: string | null;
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
  /** A deadline (#93 Nästa uppföljning): the date filters also offer "Försenad". */
  due?: boolean;
  /** Every row has a value (Nyhetsbrev): no "är tom" / "är inte tom". */
  always_set?: boolean;
  /** A relation field's target entity type. */
  relation_to?: string | null;
  /** An organization's custom field (#47): its own label (org data), help and key. */
  label?: string | null;
  help_text?: string | null;
  custom_key?: string | null;
  /** Shown only when another field has a value: `{field_key, equals}`. */
  visible_when?: { field_key: string; equals: unknown } | null;
  /** A field template's hint (#48: `attestro_tier`, the tier suggestion). */
  hint?: AttestroTierHint | null;
}

/** The Attestro tier suggestion's data on `cf_estimated_tier` (#48). */
export interface AttestroTierHint {
  kind: 'attestro_tier';
  /** The volume field, e.g. `cf_invoices_per_month`. */
  source_field: string;
  tiers: { max: number; value: string }[];
  /** The value above the last tier ("enterprise"). */
  above: string;
}

/** The record page group of custom fields (#47), "Övriga fält"; last on the page. */
export const CUSTOM_FIELDS_GROUP = 'recordPage.customFields';

/** A field's name in the UI: a custom field's own label, else its catalogue key's text. */
export function fieldLabelText(
  field: Pick<EntityField, 'label' | 'label_key'>,
  t: (key: string) => string,
): string {
  return field.label ?? t(field.label_key);
}

/** Whether a field with `visible_when` is shown for this row (#47). */
export function isFieldVisible(field: EntityField, row: Record<string, unknown>): boolean {
  const rule = field.visible_when;
  if (!rule) return true;
  const value = row[rule.field_key];
  return Array.isArray(value) ? value.includes(rule.equals) : value === rule.equals;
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
  const { t } = useTranslation();
  // Seeded options in the UI language (#134); `t` changes with the language.
  const select = useCallback(
    (data: EntityFields): EntityFields => ({
      ...data,
      fields: data.fields.map((field) =>
        field.options
          ? { ...field, options: field.options.map((o) => localizeOption(t, o)) }
          : field,
      ),
    }),
    [t],
  );
  return useQuery({
    queryKey: ['org', organization.slug, 'meta', 'fields', entityType],
    queryFn: () =>
      api<EntityFields>(
        `/o/${encodeURIComponent(organization.slug)}/meta/${encodeURIComponent(entityType)}`,
      ),
    staleTime: 5 * 60_000,
    select,
  });
}

/** History labels of org options, the seeded ones in the UI language (#134). */
function localizeOptionLabels(t: TFunction, entity: EntityMeta): EntityMeta {
  const fields: Record<string, FieldMeta> = {};
  for (const [name, field] of Object.entries(entity.fields)) {
    const keys = field.option_system_keys;
    if (!keys || !field.option_labels) {
      fields[name] = field;
      continue;
    }
    const labels: Record<string, string> = {};
    for (const [value, label] of Object.entries(field.option_labels)) {
      labels[value] = systemLabel(t, keys[value], label);
    }
    fields[name] = { ...field, option_labels: labels };
  }
  return { ...entity, fields };
}

/** The server's entity registry (labels and field types); fetched once per session. */
export function useEntityMeta() {
  const { organization } = useOrg();
  const { t } = useTranslation();
  const select = useCallback(
    (data: { entities: EntityMeta[] }) =>
      new Map(data.entities.map((entity) => [entity.entity_type, localizeOptionLabels(t, entity)])),
    [t],
  );
  return useQuery({
    queryKey: ['org', organization.slug, 'meta', 'entities'],
    queryFn: () =>
      api<{ entities: EntityMeta[] }>(`/o/${encodeURIComponent(organization.slug)}/meta/entities`),
    staleTime: Infinity,
    select,
  });
}
