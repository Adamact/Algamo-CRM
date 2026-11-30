import { GeneralSettingsPage } from '@/pages/settings/GeneralSettingsPage';
import { registerSettingsSection } from '@/settings/registry';

/** The settings sections every organization has. Other epics register theirs the same way. */
registerSettingsSection({
  id: 'general',
  labelKey: 'settings.sections.general',
  path: 'general',
  permission: 'records.read',
  order: 10,
  element: <GeneralSettingsPage />,
});
