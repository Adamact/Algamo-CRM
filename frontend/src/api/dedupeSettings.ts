import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** The organization's `dedupe` settings section (#59). */
export interface DedupeSettings {
  /** Domains that never link contacts to one company, besides the free-mail list. */
  ignored_domains: string[];
}

export const dedupeSettingsKey = (slug: string) => ['org', slug, 'settings', 'dedupe'] as const;

export function fetchDedupeSettings(slug: string): Promise<DedupeSettings> {
  return api(orgPath(slug, '/settings/sections/dedupe'));
}

/** The whole list, as the server replaces it (normalized: lowercase, no scheme or path). */
export function saveDedupeSettings(slug: string, values: DedupeSettings): Promise<DedupeSettings> {
  return api(orgPath(slug, '/settings/sections/dedupe'), {
    method: 'PATCH',
    json: { ignored_domains: values.ignored_domains },
  });
}
