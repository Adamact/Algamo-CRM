import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export type FavoriteTarget = 'company' | 'person' | 'deal' | 'saved_view';

export interface Favorite {
  id: string;
  target_type: FavoriteTarget;
  target_id: string;
  name: string;
  /** For a saved view: the object type it lists. */
  object_type: 'company' | 'person' | 'deal' | null;
  position: string;
}

export function favoritesKey(slug: string) {
  return ['org', slug, 'favorites'] as const;
}

/** The caller's own favorites in this organization (#43), in sidebar order. */
export function useFavorites() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: favoritesKey(organization.slug),
    queryFn: () => api<{ favorites: Favorite[] }>(orgPath(organization.slug, '/favorites')),
    select: (data) => data.favorites,
    retry: false,
  });
}

export function useFavoriteActions() {
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const key = favoritesKey(slug);
  const set = (favorites: Favorite[]) => queryClient.setQueryData(key, { favorites });
  return {
    async add(targetType: FavoriteTarget, targetId: string) {
      const result = await api<{ id: string; favorites: Favorite[] }>(orgPath(slug, '/favorites'), {
        method: 'POST',
        json: { target_type: targetType, target_id: targetId },
      });
      set(result.favorites);
    },
    async remove(id: string) {
      await api(orgPath(slug, `/favorites/${encodeURIComponent(id)}`), { method: 'DELETE' });
      await queryClient.invalidateQueries({ queryKey: key });
    },
    async move(id: string, place: { before_id?: string; after_id?: string }) {
      const result = await api<{ favorites: Favorite[] }>(
        orgPath(slug, `/favorites/${encodeURIComponent(id)}/move`),
        { method: 'POST', json: place },
      );
      set(result.favorites);
    },
  };
}
