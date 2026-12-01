import { AuditLogPage } from '@/pages/settings/AuditLogPage';
import { EmailSettingsPage } from '@/pages/settings/EmailSettingsPage';
import { EmailTemplatesPage } from '@/pages/settings/EmailTemplatesPage';
import { FollowUpSettingsPage } from '@/pages/settings/FollowUpSettingsPage';
import { GeneralSettingsPage } from '@/pages/settings/GeneralSettingsPage';
import { MembersPage } from '@/pages/settings/members/MembersPage';
import { SecuritySettingsPage } from '@/pages/settings/SecuritySettingsPage';
import { WorkingDaysSettingsPage } from '@/pages/settings/WorkingDaysSettingsPage';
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

// Säkerhet: the user's own sessions (#107); every member, whatever their role.
registerSettingsSection({
  id: 'security',
  labelKey: 'settings.sections.security',
  path: 'security',
  permission: 'records.read',
  order: 80,
  element: <SecuritySettingsPage />,
});

// E-post (#69): connect the user's own Outlook mailbox; every member.
registerSettingsSection({
  id: 'email',
  labelKey: 'settings.sections.email',
  path: 'email',
  permission: 'records.read',
  order: 60,
  element: <EmailSettingsPage />,
});

// E-postmallar (#73): every member reads and previews; writing needs record permissions.
registerSettingsSection({
  id: 'email-templates',
  labelKey: 'settings.sections.emailTemplates',
  path: 'email-templates',
  permission: 'records.read',
  order: 65,
  element: <EmailTemplatesPage />,
});

// Arbetsdagar and Uppföljning (#86): every member reads; owners and admins edit.
registerSettingsSection({
  id: 'working-days',
  labelKey: 'settings.sections.workingDays',
  path: 'working-days',
  permission: 'records.read',
  order: 40,
  element: <WorkingDaysSettingsPage />,
});

registerSettingsSection({
  id: 'follow-ups',
  labelKey: 'settings.sections.followUps',
  path: 'follow-ups',
  permission: 'records.read',
  order: 45,
  element: <FollowUpSettingsPage />,
});
