import type { CustomFieldDefinition, CustomObject } from '@/api/customFields';
import { updateCustomField } from '@/api/customFields';
import type { ImportEntity } from '@/api/imports';
import { settingsApi } from '@/api/settingsKunder';
import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

import type { ColumnTarget } from './autoMap';

export const OBJECT_TYPES: Record<ImportEntity, CustomObject> = {
  company: 'company',
  contact: 'person',
  deal: 'deal',
};

/** Standard select fields whose options live in `field_options` (#35). Steg is a stage. */
const STANDARD_OPTION_FIELDS = new Set(['company.industry', 'company.lead_source']);

/** Whether "+ Skapa alternativ" can add an option to this target. */
export function canAddOption(target: ColumnTarget): boolean {
  if (target.kind !== 'field') return false;
  return (
    STANDARD_OPTION_FIELDS.has(`${target.entity}.${target.field}`) || target.field.startsWith('cf_')
  );
}

/**
 * "+ Skapa alternativ" (#57, org admins): a standard field's option through the option
 * API (#35), a custom select field's through the custom-field API (#47). Both keep the
 * history and audit entries.
 */
export async function addOption(slug: string, target: ColumnTarget, label: string): Promise<void> {
  if (target.kind !== 'field' || !canAddOption(target)) throw new Error('not an option field');
  const objectType = OBJECT_TYPES[target.entity];
  if (!target.field.startsWith('cf_')) {
    await settingsApi.createOption(slug, {
      object_type: objectType,
      field_key: target.field,
      label,
    });
    return;
  }
  const key = target.field.slice(3);
  const { fields } = await api<{ fields: CustomFieldDefinition[] }>(
    `${orgPath(slug, '/custom-fields')}?object_type=${objectType}`,
  );
  const definition = fields.find((field) => field.key === key);
  if (!definition) throw new Error('custom field not found');
  await updateCustomField(slug, definition.id, { options: [label] });
}
