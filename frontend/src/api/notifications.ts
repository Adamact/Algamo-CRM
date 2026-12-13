import {
  type InfiniteData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** In-app notifications (#96). The CRM never sends them by email. */
export type NotificationType =
  | 'task_assigned'
  | 'task_due'
  | 'reply_received'
  | 'follow_ups_reassigned'
  | 'final_review_due'
  | 'daily_summary'
  | 'webhook_disabled'
  | 'newsletter_complaint';

export const NOTIFICATION_TYPES: readonly NotificationType[] = [
  'task_assigned',
  'task_due',
  'reply_received',
  'follow_ups_reassigned',
  'final_review_due',
  'daily_summary',
  'webhook_disabled',
  'newsletter_complaint',
];

export interface AppNotification {
  id: string;
  type: NotificationType;
  /** Counts only; names come from `entity_name` and `actor_name`, read at display time. */
  params: Record<string, number>;
  /** A path inside the organization (`/follow-ups`, `/people/<id>`); never an absolute URL. */
  link_path: string;
  entity_type: 'company' | 'person' | 'deal' | 'task' | 'webhook_endpoint' | null;
  entity_id: string | null;
  entity_name: string | null;
  /** The record is in Papperskorg: the item does not navigate. */
  entity_deleted: boolean;
  actor_name: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationPage {
  notifications: AppNotification[];
  next_cursor: string | null;
}

export interface NotificationSummary {
  unread: number;
  /** The sidebar badges: my overdue + today follow-ups and tasks. */
  badges: { follow_ups: number; tasks: number };
}

export interface NotificationPreference {
  type: NotificationType;
  enabled: boolean;
}

const notificationsKey = (slug: string) => ['org', slug, 'notifications'] as const;
export const notificationSummaryKey = (slug: string) =>
  [...notificationsKey(slug), 'summary'] as const;
export const notificationListKey = (slug: string) => [...notificationsKey(slug), 'list'] as const;
export const notificationPreferencesKey = (slug: string) =>
  [...notificationsKey(slug), 'preferences'] as const;

const SUMMARY_POLL_MS = 60_000;

/** Unread count and badges; polled every minute, only while the tab is visible. */
export function useNotificationSummary() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: notificationSummaryKey(organization.slug),
    queryFn: () => api<NotificationSummary>(orgPath(organization.slug, '/notifications/summary')),
    refetchInterval: SUMMARY_POLL_MS,
    refetchIntervalInBackground: false,
    // Back on the tab: the badges catch up at once instead of within a minute.
    refetchOnWindowFocus: true,
  });
}

/** The caller's notifications, newest first, 20 per page; fetched only while `enabled`. */
export function useNotifications(enabled: boolean) {
  const { organization } = useOrg();
  const slug = organization.slug;
  return useInfiniteQuery({
    queryKey: notificationListKey(slug),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams();
      if (pageParam) params.set('cursor', pageParam);
      const query = params.toString();
      return api<NotificationPage>(orgPath(slug, `/notifications${query ? `?${query}` : ''}`));
    },
    getNextPageParam: (last) => last.next_cursor,
    enabled,
    // Every opening of the panel shows what arrived since.
    staleTime: 0,
  });
}

/** After a notification changes: the badge and the list. */
function useRefreshNotifications() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: notificationSummaryKey(organization.slug) }),
      queryClient.invalidateQueries({ queryKey: notificationListKey(organization.slug) }),
    ]);
}

export function useMarkNotificationRead() {
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      api<AppNotification>(orgPath(slug, `/notifications/${encodeURIComponent(id)}/read`), {
        method: 'POST',
      }),
    onSuccess: (updated) => {
      // The item turns read in place; no refetch of every loaded page.
      queryClient.setQueryData<InfiniteData<NotificationPage>>(notificationListKey(slug), (data) =>
        data
          ? {
              ...data,
              pages: data.pages.map((page) => ({
                ...page,
                notifications: page.notifications.map((n) => (n.id === updated.id ? updated : n)),
              })),
            }
          : data,
      );
      return queryClient.invalidateQueries({ queryKey: notificationSummaryKey(slug) });
    },
  });
}

export function useMarkAllNotificationsRead() {
  const { organization } = useOrg();
  const refresh = useRefreshNotifications();
  return useMutation({
    mutationFn: () =>
      api<{ updated: number }>(orgPath(organization.slug, '/notifications/read-all'), {
        method: 'POST',
      }),
    onSuccess: () => refresh(),
  });
}

export function useNotificationPreferences() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: notificationPreferencesKey(organization.slug),
    queryFn: () =>
      api<{ preferences: NotificationPreference[] }>(
        orgPath(organization.slug, '/notifications/preferences'),
      ),
    select: (data) => data.preferences,
  });
}

/**
 * Turn one type on or off. Optimistic: the switch moves at once; only the changed type is
 * sent, so quick toggles of different types never overwrite each other. On an error the
 * stored choices are fetched again.
 */
export function useSaveNotificationPreference() {
  const { organization } = useOrg();
  const key = notificationPreferencesKey(organization.slug);
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (preference: NotificationPreference) =>
      api<{ preferences: NotificationPreference[] }>(
        orgPath(organization.slug, '/notifications/preferences'),
        { method: 'PUT', json: { preferences: [{ ...preference }] } },
      ),
    onMutate: async (preference) => {
      await queryClient.cancelQueries({ queryKey: key });
      queryClient.setQueryData<{ preferences: NotificationPreference[] }>(key, (data) =>
        data
          ? {
              preferences: data.preferences.map((p) =>
                p.type === preference.type ? { ...p, enabled: preference.enabled } : p,
              ),
            }
          : data,
      );
    },
    onError: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}
