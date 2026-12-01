import type { EntityField, FieldType } from '@/api/meta';
import type { FilterKind } from '@/lib/filters';

const LABEL_NAMES: Record<string, string> = {
  owner_user_id: 'owner',
  company_id: 'company',
  stage_id: 'stage',
  pipeline_id: 'pipeline',
  amount_minor: 'amount',
  primary_contact_id: 'primary_contact',
};

const KINDS: Partial<Record<FieldType, FilterKind>> = {
  text: 'text',
  longtext: 'text',
  select: 'select',
  user: 'user',
  relation: 'relation',
  money_minor: 'number',
  money: 'number',
  date: 'date',
  tags: 'tags',
  boolean: 'boolean',
};

/** A `GET /meta/{entity_type}` field for tests of forms and the record table. */
export function metaField(
  entity: string,
  name: string,
  type: FieldType,
  extra: Partial<EntityField> = {},
): EntityField {
  return {
    name,
    type,
    label_key: `fields.${entity}.${LABEL_NAMES[name] ?? name}.label`,
    group_key: null,
    editor: null,
    sortable: true,
    filterable: true,
    editable: true,
    default_visible: true,
    width: null,
    computed: false,
    options: null,
    filter_kind: KINDS[type] ?? null,
    relation_to: null,
    ...extra,
  };
}
