import { GeneralSettingsPage } from '@/pages/settings/GeneralSettingsPage';
import { MembersPage } from '@/pages/settings/members/MembersPage';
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

registerSettingsSection({
  id: 'members',
  labelKey: 'settings.sections.members',
  path: 'members',
  permission: 'members.read',
  order: 20,
  element: <MembersPage />,
});
