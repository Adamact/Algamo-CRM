import { useQuery, useQueryClient } from '@tanstack/react-query';

import type { TimelinePage } from '@/api/timeline';
import type { ViewConfig } from '@/features/views/viewConfig';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export type ViewObjectType = 'company' | 'person' | 'deal';
export type ViewVisibility = 'organization' | 'private';

export interface SavedView {
  id: string;
  object_type: ViewObjectType;
  name: string;
  layout: 'table' | 'kanban';
  visibility: ViewVisibility;
  is_system: boolean;
  owner_user_id: string | null;
  position: number | null;
  config: ViewConfig;
  can_edit: boolean;
  updated_at: string;
}

export function viewsKey(slug: string, objectType: string) {
  return ['org', slug, 'views', objectType] as const;
}

/** The views of one object type the caller may see (#43): shared, then their own. */
export function useViews(objectType: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: viewsKey(organization.slug, objectType),
    queryFn: () =>
      api<{ views: SavedView[] }>(
        orgPath(organization.slug, `/views?object_type=${encodeURIComponent(objectType)}`),
      ),
    select: (data) => data.views,
    retry: false,
  });
}

export function useRefreshViews() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'views'] });
}

export function createView(
  slug: string,
  body: {
    object_type: string;
    name: string;
    visibility: ViewVisibility;
    layout?: 'table' | 'kanban';
    config: ViewConfig;
  },
): Promise<{ view: SavedView }> {
  return api(orgPath(slug, '/views'), { method: 'POST', json: body });
}

export function updateView(
  slug: string,
  id: string,
  changes: Partial<Pick<SavedView, 'name' | 'visibility' | 'layout' | 'config'>>,
): Promise<{ view: SavedView }> {
  return api(orgPath(slug, `/views/${encodeURIComponent(id)}`), { method: 'PATCH', json: changes });
}

export function deleteView(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/views/${encodeURIComponent(id)}`), { method: 'DELETE' });
}

export function duplicateView(slug: string, id: string): Promise<{ view: SavedView }> {
  return api(orgPath(slug, `/views/${encodeURIComponent(id)}/duplicate`), { method: 'POST' });
}

export function useViewHistory(id: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'views', 'history', id],
    queryFn: () =>
      api<TimelinePage>(orgPath(organization.slug, `/views/${encodeURIComponent(id)}/history`)),
  });
}
