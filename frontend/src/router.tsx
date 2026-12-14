import { createBrowserRouter, Navigate, type RouteObject } from 'react-router';

import { RequireSession } from '@/components/RequireSession';
import { AppLayout } from '@/components/shell/AppLayout';
import { RouteErrorBoundary } from '@/components/states/ErrorBoundary';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { OrgLayout } from '@/org/OrgLayout';
import { AdminOrganizationsPage } from '@/pages/admin/AdminOrganizationsPage';
import { AdminUsersPage } from '@/pages/admin/AdminUsersPage';
import { StartRedirect } from '@/org/StartRedirect';
import { CompaniesPage } from '@/pages/CompaniesPage';
import { RecordPage } from '@/features/record-page/RecordPage';
import { DashboardPage } from '@/pages/DashboardPage';
import { DealsPage } from '@/pages/DealsPage';
import { FollowUpQueuePage } from '@/pages/FollowUpQueuePage';
import { ImportGuidePage } from '@/pages/import/ImportGuidePage';
import { ImportBatchDetailPage } from '@/pages/import/ImportBatchDetailPage';
import { ImportHistoryPage } from '@/pages/import/ImportHistoryPage';
import { ImportWizardPage } from '@/pages/import/ImportWizardPage';
import { MyTasksPage } from '@/pages/MyTasksPage';
import { BatchOutreachGuidePage } from '@/pages/outreach/BatchOutreachGuidePage';
import { BatchOutreachListPage } from '@/pages/outreach/BatchOutreachListPage';
import { BatchOutreachReportPage } from '@/pages/outreach/BatchOutreachReportPage';
import { BatchOutreachWizardPage } from '@/pages/outreach/BatchOutreachWizardPage';
import { ObligationsPage } from '@/pages/ObligationsPage';
import { AcceptInvitationPage } from '@/pages/AcceptInvitationPage';
import { InviteReturnPage } from '@/pages/InviteReturnPage';
import { LoginPage } from '@/pages/LoginPage';
import { ResetPasswordPage } from '@/pages/ResetPasswordPage';
import { ClaudeConsentPage } from '@/pages/ClaudeConsentPage';
import { NoOrganizationPage } from '@/pages/NoOrganizationPage';
import { PeoplePage } from '@/pages/PeoplePage';
import { QuotesPage } from '@/pages/QuotesPage';
import {
  AdminConsentResultPage,
  PublicAdminConsentPage,
} from '@/pages/public/PublicAdminConsentPage';
import { SubprocessorsPage } from '@/pages/public/SubprocessorsPage';
import { AdminConsentPage } from '@/pages/settings/AdminConsentPage';
import { RetentionReviewPage } from '@/pages/settings/RetentionReviewPage';
import { HandoverWizard } from '@/pages/settings/members/HandoverWizard';
import { NewPeriodWizard } from '@/pages/settings/members/NewPeriodWizard';
import { SettingsLayout } from '@/pages/settings/SettingsLayout';
import '@/settings/sections';
import { TrashPage } from '@/pages/TrashPage';
import { DuplicatesPage } from '@/features/dedupe/DuplicatesPage';

/**
 * Routes in English, labels in Swedish (catalog). Every page except /login needs a
 * session. Tenant pages live under /o/:orgSlug (the organization is in the URL, so two
 * tabs can show two organizations); they render inside the shell, and so do their
 * errors and the 404 page.
 */
export const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  // Joining and password reset links work signed out (#25).
  { path: '/invite/:token', element: <AcceptInvitationPage /> },
  { path: '/invite-return', element: <InviteReturnPage /> },
  { path: '/reset-password/:token', element: <ResetPasswordPage /> },
  // Admin consent for locked-down Microsoft 365 tenants (#71): the helper for people
  // who cannot sign in, and where Microsoft sends the administrator afterwards.
  { path: '/admin-consent', element: <PublicAdminConsentPage /> },
  { path: '/admin-consent/result', element: <AdminConsentResultPage /> },
  // The public sub-processor list (#114): no session, no API call.
  { path: '/underbitraden', element: <SubprocessorsPage /> },
  {
    path: '/',
    element: <RequireSession />,
    children: [
      { index: true, element: <StartRedirect /> },
      { path: 'no-organization', element: <NoOrganizationPage /> },
      // The Claude connector's consent page (#391): Claude sends the member here.
      { path: 'connect/claude', element: <ClaudeConsentPage /> },
      // Platform admin only (#28); everyone else sees the 404 page.
      { path: 'admin', element: <Navigate to="/admin/users" replace /> },
      { path: 'admin/organizations', element: <AdminOrganizationsPage /> },
      { path: 'admin/users', element: <AdminUsersPage /> },
      {
        path: 'o/:orgSlug',
        element: <OrgLayout />,
        children: [
          {
            element: <AppLayout />,
            children: [
              {
                errorElement: <RouteErrorBoundary />,
                children: [
                  // "Följ upp idag" is the start page (the follow-up epic may change this).
                  { index: true, element: <Navigate to="follow-ups" replace /> },
                  { path: 'companies', element: <CompaniesPage /> },
                  { path: 'people', element: <PeoplePage /> },
                  { path: 'deals', element: <DealsPage /> },
                  // Offerter (#120); `?quote=<id>` opens a quote's panel.
                  { path: 'quotes', element: <QuotesPage /> },
                  // Record pages (#39).
                  { path: 'companies/:id', element: <RecordPage entity="company" /> },
                  { path: 'people/:id', element: <RecordPage entity="person" /> },
                  { path: 'deals/:id', element: <RecordPage entity="deal" /> },
                  // "Följ upp idag" (#90).
                  { path: 'follow-ups', element: <FollowUpQueuePage /> },
                  // Översikt (#97).
                  { path: 'oversikt', element: <DashboardPage /> },
                  { path: 'uppgifter', element: <MyTasksPage /> },
                  { path: 'importera', element: <ImportWizardPage /> },
                  { path: 'importera/guide', element: <ImportGuidePage /> },
                  // Importhistorik (#61).
                  { path: 'importera/historik', element: <ImportHistoryPage /> },
                  { path: 'importera/historik/:batchId', element: <ImportBatchDetailPage /> },
                  // Utskick (#145): batch drafts, their wizard and reports.
                  { path: 'utskick', element: <BatchOutreachListPage /> },
                  { path: 'utskick/ny', element: <BatchOutreachWizardPage /> },
                  { path: 'utskick/guide', element: <BatchOutreachGuidePage /> },
                  { path: 'utskick/:batchId', element: <BatchOutreachReportPage /> },
                  // Motprestationer (#50).
                  { path: 'motprestationer', element: <ObligationsPage /> },
                  // Överlämning (#31), before the settings sections it sits under.
                  { path: 'settings/members/:userId/handover', element: <HandoverWizard /> },
                  { path: 'settings/members/new-period', element: <NewPeriodWizard /> },
                  // "Kräver godkännande av en IT-administratör" (#71), before the sections.
                  { path: 'settings/email/admin-consent', element: <AdminConsentPage /> },
                  // Gallring (#117): org admins review flagged contacts.
                  { path: 'settings/privacy/retention', element: <RetentionReviewPage /> },
                  // Sections come from the settings registry (@/settings/registry).
                  { path: 'settings/:section?', element: <SettingsLayout /> },
                  { path: 'trash', element: <TrashPage /> },
                  { path: 'dubbletter', element: <DuplicatesPage /> },
                  { path: '*', element: <NotFoundPage /> },
                ],
              },
            ],
          },
        ],
      },
      {
        path: '*',
        element: (
          <main className="placeholder">
            <NotFoundPage />
          </main>
        ),
      },
    ],
  },
];

export function createAppRouter() {
  return createBrowserRouter(routes);
}
