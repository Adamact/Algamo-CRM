import { AuditLogPage } from '@/pages/settings/AuditLogPage';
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

registerSettingsSection({
  id: 'audit-log',
  labelKey: 'settings.sections.auditLog',
  path: 'audit-log',
  permission: 'audit.read',
  order: 90,
  element: <AuditLogPage />,
});
