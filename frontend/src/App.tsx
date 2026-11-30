import { QueryClientProvider } from '@tanstack/react-query';
import { createBrowserRouter, RouterProvider } from 'react-router';

import { queryClient } from '@/lib/queryClient';

function HomePage() {
  // Temporary literal; moved into the Swedish message catalog in #6.
  return (
    <main className="placeholder">
      <h1>Älgamo CRM</h1>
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
