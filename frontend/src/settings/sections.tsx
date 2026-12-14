import { ApiKeysPage } from '@/pages/settings/ApiKeysPage';
import { AppearanceSettingsPage } from '@/pages/settings/AppearanceSettingsPage';
import { ProfileSettingsPage } from '@/pages/settings/ProfileSettingsPage';
import { AuditLogPage } from '@/pages/settings/AuditLogPage';
import { ClaudeSettingsPage } from '@/pages/settings/ClaudeSettingsPage';
import { DuplicateSettingsSection } from '@/pages/settings/DuplicateSettingsSection';
import { EmailSettingsPage } from '@/pages/settings/EmailSettingsPage';
import { EmailTemplatesPage } from '@/pages/settings/EmailTemplatesPage';
import { FieldsSettingsPage } from '@/pages/settings/FieldsSettingsPage';
import { FollowUpSettingsPage } from '@/pages/settings/FollowUpSettingsPage';
import { FunnelSettingsPage } from '@/pages/settings/FunnelSettingsPage';
import { GoalsSettingsPage } from '@/pages/settings/GoalsSettingsPage';
import { GeneralSettingsPage } from '@/pages/settings/GeneralSettingsPage';
import { ImportSettingsSection } from '@/pages/settings/ImportSettingsSection';
import { InboundFormsPage } from '@/pages/settings/InboundFormsPage';
import { MembersPage } from '@/pages/settings/members/MembersPage';
import { DataExportSettingsSection } from '@/pages/settings/DataExportSettingsSection';
import { NewsletterEspPage } from '@/pages/settings/NewsletterEspPage';
import { NewsletterGeneralPage } from '@/pages/settings/NewsletterGeneralPage';
import { NewsletterSignupPage } from '@/pages/settings/NewsletterSignupPage';
import { NewsletterSuppressionsPage } from '@/pages/settings/NewsletterSuppressionsPage';
import { NotificationSettingsPage } from '@/pages/settings/NotificationSettingsPage';
import { PrivacySettingsPage } from '@/pages/settings/PrivacySettingsPage';
import { SavedMappingsSection } from '@/pages/settings/SavedMappingsSection';
import { PipelinesSettingsPage } from '@/pages/settings/PipelinesSettingsPage';
import { QuoteTiersPage } from '@/pages/settings/QuoteTiersPage';
import { SecuritySettingsPage } from '@/pages/settings/SecuritySettingsPage';
import { SponsorPackagesSettingsPage } from '@/pages/settings/SponsorPackagesSettingsPage';
import { SupportAccessPage } from '@/pages/settings/SupportAccessPage';
import { WorkingDaysSettingsPage } from '@/pages/settings/WorkingDaysSettingsPage';
import { FortnoxPage } from '@/pages/settings/FortnoxPage';
import { WebhooksPage } from '@/pages/settings/WebhooksPage';
import { InstallAppPage } from '@/features/pwa/InstallAppPage';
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

// Support (#33): owners grant the platform admin temporary access.
registerSettingsSection({
  id: 'support',
  labelKey: 'settings.sections.support',
  path: 'support',
  permission: 'org.settings.update',
  order: 85,
  element: <SupportAccessPage />,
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

// Profil (#134): the user's own language, stored on the account; every member.
registerSettingsSection({
  id: 'profile',
  labelKey: 'settings.sections.profile',
  path: 'profile',
  permission: 'records.read',
  order: 77,
  element: <ProfileSettingsPage />,
});

// Utseende: the user's own font, stored on the account (all organizations); every member.
registerSettingsSection({
  id: 'appearance',
  labelKey: 'settings.sections.appearance',
  path: 'appearance',
  permission: 'records.read',
  order: 78,
  element: <AppearanceSettingsPage />,
});

// Installera appen (#133): home-screen install; every member.
registerSettingsSection({
  id: 'install-app',
  labelKey: 'settings.sections.installApp',
  path: 'app',
  permission: 'records.read',
  order: 85,
  element: <InstallAppPage />,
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

// Notiser (#96): the member's own on/off per notification type; every member.
registerSettingsSection({
  id: 'notifications',
  labelKey: 'settings.sections.notifications',
  path: 'notifications',
  permission: 'records.read',
  order: 62,
  element: <NotificationSettingsPage />,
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

// Översikt → Tratt (#98): every member reads the funnel's mapping; owners and admins edit.
registerSettingsSection({
  id: 'dashboard',
  labelKey: 'settings.sections.dashboard',
  path: 'dashboard',
  permission: 'records.read',
  order: 47,
  element: <FunnelSettingsPage />,
});

// Mål (#99): every member sees the goals; owners and admins edit them.
registerSettingsSection({
  id: 'goals',
  labelKey: 'settings.sections.goals',
  path: 'goals',
  permission: 'records.read',
  order: 48,
  element: <GoalsSettingsPage />,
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

// Offertnivåer (#120): owners and admins only; every member reads the tiers through the
// quote form, so the section is hidden from everyone else.
registerSettingsSection({
  id: 'quote-tiers',
  labelKey: 'settings.sections.quoteTiers',
  path: 'quote-tiers',
  permission: 'org.settings.update',
  order: 38,
  element: <QuoteTiersPage />,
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

// Sparade mappningar (#66): saved import column mappings; everyone who may import.
registerSettingsSection({
  id: 'saved-mappings',
  labelKey: 'settings.sections.savedMappings',
  path: 'saved-mappings',
  permission: 'import',
  order: 39,
  element: <SavedMappingsSection />,
});

// Data och export (#64): the organization's backup; owners and admins.
registerSettingsSection({
  id: 'data-export',
  labelKey: 'settings.sections.dataExport',
  path: 'data-export',
  permission: 'records.export',
  order: 75,
  element: <DataExportSettingsSection />,
});

// API (#135): the organization's API keys; owners and admins only.
registerSettingsSection({
  id: 'api',
  labelKey: 'settings.sections.api',
  path: 'api',
  permission: 'api_keys.manage',
  order: 85,
  element: <ApiKeysPage />,
});

// Claude (#391): the Claude connector. Every member sees the address and their own
// connections; admins switch it on, allow changes through it and see everyone's.
registerSettingsSection({
  id: 'claude',
  labelKey: 'settings.sections.claude',
  path: 'claude',
  permission: 'records.read',
  order: 86.5,
  element: <ClaudeSettingsPage />,
});

// Fortnox (#129): Älgamo's own Fortnox, read only; admins only, and only when the platform
// admin has turned it on for the organization (the API answers 404 otherwise).
registerSettingsSection({
  id: 'fortnox',
  labelKey: 'settings.sections.fortnox',
  path: 'fortnox',
  permission: 'org.settings.update',
  order: 87,
  element: <FortnoxPage />,
  isVisible: (org) => org.fortnoxEnabled,
});

// Webhooks (#137): signed record events to the organization's own systems; admins only.
registerSettingsSection({
  id: 'webhooks',
  labelKey: 'settings.sections.webhooks',
  path: 'webhooks',
  permission: 'org.settings.update',
  order: 86,
  element: <WebhooksPage />,
});

// Inkommande formulär (#123): a website's signed form submissions become leads; admins only.
registerSettingsSection({
  id: 'inbound-forms',
  labelKey: 'settings.sections.inboundForms',
  path: 'inbound-forms',
  permission: 'org.settings.update',
  order: 70,
  element: <InboundFormsPage />,
});

// Nyhetsbrev (#139): admins only. The ESP (#146) and signup form (#147) tabs add theirs
// next to these, in the 71–74 range.
registerSettingsSection({
  id: 'newsletter-general',
  labelKey: 'settings.sections.newsletterGeneral',
  path: 'newsletter',
  permission: 'org.settings.update',
  order: 71,
  element: <NewsletterGeneralPage />,
});

registerSettingsSection({
  id: 'newsletter-suppressions',
  labelKey: 'settings.sections.newsletterSuppressions',
  path: 'newsletter-suppressions',
  permission: 'org.settings.update',
  order: 72,
  element: <NewsletterSuppressionsPage />,
});

// E-posttjänst (#146): the organization's own ESP account, its segments and sync status.
registerSettingsSection({
  id: 'newsletter-esp',
  labelKey: 'settings.sections.newsletterEsp',
  path: 'newsletter-esp',
  permission: 'org.settings.update',
  order: 73,
  element: <NewsletterEspPage />,
});

// Anmälningsformulär (#147): the endpoints the website posts signups to (#143).
registerSettingsSection({
  id: 'newsletter-signup',
  labelKey: 'settings.sections.newsletterSignup',
  path: 'newsletter-signup',
  permission: 'org.settings.update',
  order: 74,
  element: <NewsletterSignupPage />,
});
