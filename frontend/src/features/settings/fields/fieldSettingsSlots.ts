import type { ReactNode } from 'react';

import type { OptionObject } from '@/api/settingsKunder';

/**
 * Extra sections on an object tab of Inställningar → Fält och taggar (#46). Custom fields
 * (#47) register "Anpassade fält" here instead of editing the page:
 *
 *     registerFieldSettingsSection({ id: 'custom-fields', objectType: 'company', order: 20,
 *       render: () => <CustomFieldsSection objectType="company" /> });
 *
 * The built-in select options are order 10.
 */
export interface FieldSettingsSection {
  id: string;
  objectType: OptionObject;
  order: number;
  render: () => ReactNode;
}

const sections: FieldSettingsSection[] = [];

export function registerFieldSettingsSection(section: FieldSettingsSection): () => void {
  const index = sections.findIndex(
    (s) => s.id === section.id && s.objectType === section.objectType,
  );
  if (index >= 0) sections.splice(index, 1);
  sections.push(section);
  sections.sort((a, b) => a.order - b.order);
  return () => {
    const at = sections.indexOf(section);
    if (at >= 0) sections.splice(at, 1);
  };
}

export function fieldSettingsSections(objectType: OptionObject): FieldSettingsSection[] {
  return sections.filter((section) => section.objectType === objectType);
}
