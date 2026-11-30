import { createBrowserRouter, Navigate, type RouteObject } from 'react-router';

import { RequireSession } from '@/components/RequireSession';
import { AppLayout } from '@/components/shell/AppLayout';
import { RouteErrorBoundary } from '@/components/states/ErrorBoundary';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { CompaniesPage } from '@/pages/CompaniesPage';
import { DealsPage } from '@/pages/DealsPage';
import { FollowUpsPage } from '@/pages/FollowUpsPage';
import { LoginPage } from '@/pages/LoginPage';
import { PeoplePage } from '@/pages/PeoplePage';
import { SettingsPage } from '@/pages/SettingsPage';

/**
 * Routes in English, labels in Swedish (catalog). Every page except /login needs a
 * session; pages render inside the shell, and so do their errors and the 404 page.
 */
export const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  {
    element: <RequireSession />,
    children: [
      {
        element: <AppLayout />,
        children: [
          {
            errorElement: <RouteErrorBoundary />,
            children: [
              // "Följ upp idag" is the start page (the follow-up epic may change this).
              { index: true, element: <Navigate to="/follow-ups" replace /> },
              { path: 'companies', element: <CompaniesPage /> },
              { path: 'people', element: <PeoplePage /> },
              { path: 'deals', element: <DealsPage /> },
              { path: 'follow-ups', element: <FollowUpsPage /> },
              { path: 'settings', element: <SettingsPage /> },
              { path: '*', element: <NotFoundPage /> },
            ],
          },
        ],
      },
    ],
  },
];

export function createAppRouter() {
  return createBrowserRouter(routes);
}
