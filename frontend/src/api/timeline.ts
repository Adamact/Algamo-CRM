import { useInfiniteQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { useOrg } from '@/org/useOrg';

export interface TimelineActor {
  type: 'user' | 'system' | 'import' | 'integration' | 'support';
  user_id: string | null;
  /** Null for system actors and for users that no longer exist; for `integration`, a
   * website form's name (#123, "Webbformulär: name") or an API key's (#136, "API: name"). */
  name: string | null;
  /** Which integration wrote it (timeline only); absent elsewhere, e.g. in the audit log. */
  integration?: 'inbound_form' | 'api' | null;
  inactive: boolean;
  /** The user no longer exists (erased): shown as "Tidigare medlem". */
  unknown: boolean;
}

export interface FieldChange {
  field: string;
  old: unknown;
  new: unknown;
}

export interface HistoryPayload {
  action: 'created' | 'updated' | 'deleted' | 'restored' | 'erased';
  entity_type: string;
  changes: FieldChange[];
  event_count: number;
  /** Where an import (#60) or its undo (#61) took the change from: the file name; or the
   * API key that made it (#136). */
  source_detail?: {
    file_name?: string;
    sheet_name?: string;
    row_number?: number;
    api_key_name?: string;
    api_key_prefix?: string;
  };
}

export interface TimelineItemData<P = Record<string, unknown>> {
  /** `history` for field history; other epics add `note`, `email`, … */
  kind: string;
  id: string;
  occurred_at: string;
  actor: TimelineActor;
  source: string;
  payload: P;
}

export interface TimelineUser {
  name: string | null;
  inactive: boolean;
  unknown: boolean;
}

export interface TimelinePage {
  items: TimelineItemData[];
  next_cursor: string | null;
  /** Names of users referenced by user fields (and actors), by id. */
  users: Record<string, TimelineUser>;
  /** Names of records referenced by relation fields (#36), by id. */
  records?: Record<string, TimelineRecord>;
}

export interface TimelineRecord {
  name: string | null;
  entity_type: string;
  deleted: boolean;
  /** A seeded stage or pipeline not renamed since (#134): shown in the UI language. */
  system_key?: string | null;
}

export const TIMELINE_PAGE_SIZE = 50;

export function timelineQueryKey(slug: string, entityType: string, entityId: string) {
  return ['org', slug, 'timeline', entityType, entityId] as const;
}

/** Item kinds to show (the filter chips, #40); undefined: all of them. */
export type TimelineKinds = readonly string[] | undefined;

/** A record's timeline, newest first, 50 per page ("Visa fler" loads the next). */
export function useTimeline(entityType: string, entityId: string, kinds?: TimelineKinds) {
  const { organization } = useOrg();
  const slug = organization.slug;
  return useInfiniteQuery({
    queryKey: [...timelineQueryKey(slug, entityType, entityId), kinds ?? 'all'],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: String(TIMELINE_PAGE_SIZE) });
      if (pageParam) params.set('cursor', pageParam);
      if (kinds) params.set('kinds', kinds.join(','));
      return api<TimelinePage>(
        `/o/${encodeURIComponent(slug)}/timeline/${encodeURIComponent(entityType)}/${encodeURIComponent(entityId)}?${params}`,
      );
    },
    getNextPageParam: (last) => last.next_cursor,
  });
}
