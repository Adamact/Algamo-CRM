import { useQuery, useQueryClient } from '@tanstack/react-query';

import type { Person } from '@/api/people';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export const LEGAL_BASES = [
  'legitimate_interest',
  'contract',
  'consent',
  'legal_obligation',
  'other',
] as const;
export const DATA_SOURCES = [
  'manual',
  'import',
  'email',
  'web_form',
  'referral',
  'event',
  'other',
] as const;

export type LegalBasis = (typeof LEGAL_BASES)[number];
export type DataSource = (typeof DATA_SOURCES)[number];

/** The organization's privacy settings (#111). */
export interface PrivacySettings {
  default_legal_basis: LegalBasis;
  lia_text: string | null;
  lia_updated_at: string | null;
  lia_updated_by: string | null;
  privacy_notice_url: string | null;
  stale_after_months: number;
  /** Gallring (#117, #383): null means the defaults, the stages of a won deal. */
  retention_exempt_stage_ids: string[] | null;
  /** Company status values; null means `DEFAULT_EXEMPT_COMPANY_STATUSES`. */
  retention_exempt_company_statuses: string[] | null;
}

/** The statuses the retention scan exempts until an admin chooses (crm.privacy.retention). */
export const DEFAULT_EXEMPT_COMPANY_STATUSES: readonly string[] = ['customer', 'sponsor'];

/** A contact's privacy fields (#111), as `GET /people/{id}` returns them. */
export interface ContactPrivacy {
  legal_basis: LegalBasis;
  legal_basis_note: string | null;
  data_source: DataSource;
  data_source_detail: string | null;
  collected_at: string;
  privacy_info_provided_at: string | null;
  do_not_contact: boolean;
  objected_at: string | null;
  objection_note: string | null;
}

export type ContactPrivacyChanges = Partial<
  Pick<
    ContactPrivacy,
    | 'legal_basis'
    | 'legal_basis_note'
    | 'data_source'
    | 'data_source_detail'
    | 'privacy_info_provided_at'
    | 'do_not_contact'
    | 'objection_note'
  >
>;

function settingsKey(slug: string) {
  return ['org', slug, 'settings', 'privacy'] as const;
}

export function usePrivacySettings() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: settingsKey(organization.slug),
    queryFn: () =>
      api<{ settings: PrivacySettings }>(orgPath(organization.slug, '/settings/privacy')),
    select: (data) => data.settings,
  });
}

export function useRefreshPrivacySettings() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: settingsKey(organization.slug) });
}

export function savePrivacySettings(
  slug: string,
  values: Partial<
    Pick<
      PrivacySettings,
      | 'default_legal_basis'
      | 'lia_text'
      | 'privacy_notice_url'
      | 'stale_after_months'
      | 'retention_exempt_stage_ids'
      | 'retention_exempt_company_statuses'
    >
  >,
): Promise<{ settings: PrivacySettings }> {
  return api(orgPath(slug, '/settings/privacy'), { method: 'PUT', json: values });
}

export function saveContactPrivacy(
  slug: string,
  personId: string,
  changes: ContactPrivacyChanges,
): Promise<{ person: Person & ContactPrivacy }> {
  return api(orgPath(slug, `/people/${encodeURIComponent(personId)}/privacy`), {
    method: 'PUT',
    json: changes,
  });
}

/**
 * Lift the GDPR suppression of an address (#112): only an admin, only with a reason,
 * e.g. "Personen har själv bett om att bli kund". Audited.
 */
export function removeSuppression(
  slug: string,
  email: string,
  reason: string,
): Promise<{ removed: boolean }> {
  return api(orgPath(slug, '/privacy/suppressions/remove'), {
    method: 'POST',
    json: { email, reason },
  });
}
