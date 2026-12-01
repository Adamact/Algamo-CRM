import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** Custom field definitions (#47). */

export type CustomObject = 'company' | 'person' | 'deal';
export type CustomType =
  | 'text'
  | 'long_text'
  | 'number'
  | 'money'
  | 'date'
  | 'boolean'
  | 'select'
  | 'multi_select'
  | 'url'
  | 'email'
  | 'user';

export const CUSTOM_TYPES: CustomType[] = [
  'text',
  'long_text',
  'number',
  'money',
  'date',
  'boolean',
  'select',
  'multi_select',
  'url',
  'email',
  'user',
];

export interface CustomFieldDefinition {
  id: string;
  object_type: CustomObject;
  key: string;
  field_name: string;
  label: string;
  help_text: string | null;
  type: CustomType;
  is_required: boolean;
  visible_when: { field_key: string; equals: unknown } | null;
  position: number;
  is_active: boolean;
  source_template: string | null;
  updated_at: string;
}

// A type alias, not an interface: the API client takes it as a JSON body.
export type DefinitionInput = {
  object_type?: CustomObject;
  label?: string;
  help_text?: string | null;
  type?: CustomType;
  is_required?: boolean;
  is_active?: boolean;
  options?: string[];
};

export function customFieldsKey(slug: string, objectType: CustomObject) {
  return ['org', slug, 'custom-fields', objectType] as const;
}

export function useCustomFields(objectType: CustomObject) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: customFieldsKey(organization.slug, objectType),
    queryFn: () =>
      api<{ fields: CustomFieldDefinition[]; max_active: number }>(
        `${orgPath(organization.slug, '/custom-fields')}?object_type=${objectType}`,
      ),
  });
}

export function createCustomField(slug: string, body: DefinitionInput) {
  return api<{ field: CustomFieldDefinition }>(orgPath(slug, '/custom-fields'), {
    method: 'POST',
    json: body,
  });
}

export function updateCustomField(slug: string, id: string, body: DefinitionInput) {
  return api<{ field: CustomFieldDefinition }>(orgPath(slug, `/custom-fields/${id}`), {
    method: 'PATCH',
    json: body,
  });
}

export function reorderCustomFields(slug: string, objectType: CustomObject, ids: string[]) {
  return api<{ fields: CustomFieldDefinition[] }>(orgPath(slug, '/custom-fields/reorder'), {
    method: 'POST',
    json: { object_type: objectType, ids },
  });
}
