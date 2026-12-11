import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';

/** Platform notices the signed-in user dismissed (#114); per user, not per organization. */
const NOTICES_KEY = ['me', 'notices'] as const;

export function useDismissedNotices(enabled = true) {
  return useQuery({
    queryKey: NOTICES_KEY,
    queryFn: () => api<{ dismissed: string[] }>('/me/notices'),
    select: (data) => new Set(data.dismissed),
    staleTime: 60 * 60 * 1000,
    retry: false,
    enabled,
  });
}

export function useDismissNotice() {
  const queryClient = useQueryClient();
  return async (key: string) => {
    // Hide it at once; the request makes it stick.
    queryClient.setQueryData<{ dismissed: string[] }>(NOTICES_KEY, (data) => ({
      dismissed: [...(data?.dismissed ?? []), key],
    }));
    await api<void>(`/me/notices/${encodeURIComponent(key)}/dismiss`, { method: 'POST' });
  };
}
