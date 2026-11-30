import { QueryClientProvider } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { createBrowserRouter, type RouteObject, RouterProvider } from 'react-router';

import { RequireSession } from '@/components/RequireSession';
import { queryClient } from '@/lib/queryClient';
import { useLogout, useSession } from '@/lib/session';
import { LoginPage } from '@/pages/LoginPage';

/** Placeholder start page until the app shell lands (#9). */
function HomePage() {
  const { t } = useTranslation();
  const session = useSession();
  const logout = useLogout();
  return (
    <main className="placeholder">
      <h1>{t('common.appName')}</h1>
      {session.data && <p>{t('auth.signedInAs', { name: session.data.user.display_name })}</p>}
      <button type="button" onClick={() => void logout()}>
        {t('auth.signOut')}
      </button>
    </main>
  );
}

/** Every page except /login needs a session. */
export const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  {
    element: <RequireSession />,
    children: [
      { path: '/', element: <HomePage /> },
      { path: '*', element: <HomePage /> },
    ],
  },
];

const router = createBrowserRouter(routes);

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
