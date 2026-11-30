import { QueryClientProvider } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { createBrowserRouter, RouterProvider } from 'react-router';

import { queryClient } from '@/lib/queryClient';

function HomePage() {
  const { t } = useTranslation();
  return (
    <main className="placeholder">
      <h1>{t('common.appName')}</h1>
    </main>
  );
}

const router = createBrowserRouter([{ path: '/', element: <HomePage /> }]);

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
