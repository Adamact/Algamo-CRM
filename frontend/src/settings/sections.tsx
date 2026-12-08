import { AuditLogPage } from '@/pages/settings/AuditLogPage';
import { DuplicateSettingsSection } from '@/pages/settings/DuplicateSettingsSection';
import { EmailSettingsPage } from '@/pages/settings/EmailSettingsPage';
import { EmailTemplatesPage } from '@/pages/settings/EmailTemplatesPage';
import { FieldsSettingsPage } from '@/pages/settings/FieldsSettingsPage';
import { FollowUpSettingsPage } from '@/pages/settings/FollowUpSettingsPage';
import { GeneralSettingsPage } from '@/pages/settings/GeneralSettingsPage';
import { ImportSettingsSection } from '@/pages/settings/ImportSettingsSection';
import { MembersPage } from '@/pages/settings/members/MembersPage';
import { PrivacySettingsPage } from '@/pages/settings/PrivacySettingsPage';
import { PipelinesSettingsPage } from '@/pages/settings/PipelinesSettingsPage';
import { SecuritySettingsPage } from '@/pages/settings/SecuritySettingsPage';
import { SponsorPackagesSettingsPage } from '@/pages/settings/SponsorPackagesSettingsPage';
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

// Pipelines and Fält och taggar (#46): every member reads; editing needs
// org.settings.update (admins and owners).
registerSettingsSection({
  id: 'pipelines',
  labelKey: 'settings.sections.pipelines',
  path: 'pipelines',
  permission: 'records.read',
  order: 30,
  element: <PipelinesSettingsPage />,
});

registerSettingsSection({
  id: 'fields',
  labelKey: 'settings.sections.fields',
  path: 'fields',
  permission: 'records.read',
  order: 35,
  element: <FieldsSettingsPage />,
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

// Sponsorpaket (#49): only organizations with a sponsorship pipeline; admins edit.
registerSettingsSection({
  id: 'sponsor-packages',
  labelKey: 'settings.sections.sponsorPackages',
  path: 'sponsor-packages',
  permission: 'records.read',
  order: 37,
  element: <SponsorPackagesSettingsPage />,
  isVisible: (org) => org.pipelineKinds.includes('sponsorship'),
});

// Integritet (#111): every member reads the privacy settings; admins edit them.
registerSettingsSection({
  id: 'privacy',
  labelKey: 'settings.sections.privacy',
  path: 'privacy',
  permission: 'records.read',
  order: 70,
  element: <PrivacySettingsPage />,
});

// Dubbletter (#59): domains that never link companies; every member reads, admins edit.
registerSettingsSection({
  id: 'duplicates',
  labelKey: 'settings.sections.duplicates',
  path: 'duplicates',
  permission: 'records.read',
  order: 38,
  element: <DuplicateSettingsSection />,
});

// Import (#61): the way to Importhistorik; every member who may import.
registerSettingsSection({
  id: 'import',
  labelKey: 'settings.sections.import',
  path: 'import',
  permission: 'import',
  order: 39,
  element: <ImportSettingsSection />,
});
