import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export interface Tag {
  id: string;
  name: string;
  color: string | null;
}

function tagsKey(slug: string) {
  return ['org', slug, 'tags'] as const;
}

/** The organization's tags, by name. */
export function useTags() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: tagsKey(organization.slug),
    queryFn: () => api<{ tags: Tag[] }>(orgPath(organization.slug, '/tags')),
    select: (data) => data.tags,
  });
}

/** "Skapa tagg ”{namn}”": returns the existing tag when the name is taken. */
export function useCreateTag() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; color?: string | null }) =>
      api<{ tag: Tag; created: boolean }>(orgPath(organization.slug, '/tags'), {
        method: 'POST',
        json: body,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tagsKey(organization.slug) }),
  });
}
