import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

export interface GeneralSettings {
  name: string;
  slug: string;
  kind: 'company' | 'association' | 'other';
  default_locale: 'sv' | 'en';
  time_zone: string;
  currency: 'SEK' | 'EUR' | 'NOK' | 'DKK' | 'USD';
  accent_color: string;
  updated_at: string;
  updated_by: { id: string; name: string } | null;
  can_edit: boolean;
  can_change_slug: boolean;
}

export type GeneralPatch = Partial<
  Pick<
    GeneralSettings,
    'name' | 'kind' | 'default_locale' | 'time_zone' | 'currency' | 'accent_color'
  >
> & { expected_updated_at: string };

export function fetchGeneralSettings(slug: string): Promise<GeneralSettings> {
  return api(orgPath(slug, '/settings/general'));
}

export function saveGeneralSettings(slug: string, patch: GeneralPatch): Promise<GeneralSettings> {
  return api(orgPath(slug, '/settings/general'), { method: 'PATCH', json: patch });
}

export function checkSlug(
  slug: string,
  candidate: string,
): Promise<{ available: boolean; reason: string | null }> {
  return api(
    `${orgPath(slug, '/settings/slug-availability')}?slug=${encodeURIComponent(candidate)}`,
  );
}

export function changeSlug(slug: string, candidate: string): Promise<{ slug: string }> {
  return api(orgPath(slug, '/settings/slug'), { method: 'PATCH', json: { slug: candidate } });
}
