import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query';

import { ApiError } from '@/lib/api';

/** Query key of `GET /api/auth/session` (see `@/lib/session`). */
export const SESSION_QUERY_KEY = ['auth', 'session'] as const;

function isSessionQuery(queryKey: readonly unknown[]): boolean {
  return queryKey[0] === SESSION_QUERY_KEY[0] && queryKey[1] === SESSION_QUERY_KEY[1];
}

export function createQueryClient(): QueryClient {
  /**
   * A 401 from any request means the session ended (logout elsewhere, expiry, a
   * deactivated member). Resetting the session query makes `RequireSession` refetch it,
   * get the 401 and redirect to `/login?return_to=<path>`.
   */
  function onUnauthorized(error: unknown, queryKey?: readonly unknown[]): void {
    if (!(error instanceof ApiError) || error.status !== 401) return;
    if (queryKey && isSessionQuery(queryKey)) return;
    void client.resetQueries({ queryKey: SESSION_QUERY_KEY });
  }

  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: (error, query) => onUnauthorized(error, query.queryKey),
    }),
    mutationCache: new MutationCache({
      onError: (error) => onUnauthorized(error),
    }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        // Client errors (4xx) will not succeed on retry.
        retry: (failureCount, error) =>
          !(error instanceof ApiError && error.status < 500) && failureCount < 2,
      },
    },
  });
  return client;
}

export const queryClient = createQueryClient();
