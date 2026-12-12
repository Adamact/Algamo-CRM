import { useQuery, useQueryClient } from '@tanstack/react-query';

import { recordKey } from '@/api/patchRecord';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** What the chip says (#139): a consent state, or why the contact is suppressed. */
export const NEWSLETTER_STATES = [
  'subscribed',
  'pending',
  'existing_customer',
  'none',
  'unsubscribed',
  'bounced',
  'complaint',
  'blocked',
] as const;
export type NewsletterState = (typeof NEWSLETTER_STATES)[number];

/** The `newsletter_status` column and filter: the suppressed states fold into one. */
export const NEWSLETTER_STATUSES = [
  'subscribed',
  'existing_customer',
  'pending',
  'suppressed',
  'none',
] as const;
export type NewsletterStatus = (typeof NEWSLETTER_STATUSES)[number];

export interface NewsletterSummary {
  state: NewsletterState;
  status: NewsletterStatus;
  /** The date the chip shows (confirmed, customer since, suppressed on), or null. */
  since: string | null;
}

export type SuppressionReason =
  'unsubscribed' | 'hard_bounce' | 'complaint' | 'manual_opt_out' | 'erased' | 'admin_block';

/** One newsletter consent with its proof (#138). IP and user agent only for admins. */
export interface NewsletterConsent {
  id: string;
  channel: string;
  basis: 'double_opt_in' | 'existing_customer';
  status: 'pending' | 'confirmed' | 'withdrawn' | 'expired';
  source: 'website_form' | 'crm_manual' | 'esp_import';
  source_detail: string | null;
  email: string;
  consent_text: string | null;
  consent_text_version: string | null;
  requested_at: string | null;
  confirmed_at: string | null;
  withdrawn_at: string | null;
  withdrawal_source: string | null;
  expired_at: string | null;
  customer_since: string | null;
  opt_out_offered_at_collection: boolean | null;
  attested_by_user_id: string | null;
  ip_address?: string | null;
  user_agent?: string | null;
}

/** A row of the suppression list: a hash prefix, never an address. */
export interface Suppression {
  id: string;
  hash_prefix: string;
  reason: SuppressionReason;
  source: string;
  note: string | null;
  created_at: string;
  created_by_user_id: string | null;
  lifted_at: string | null;
  lifted_by_consent_id: string | null;
}

/** `GET /people/{id}/newsletter`. */
export interface PersonNewsletter {
  status: 'subscribed' | 'pending' | 'suppressed' | 'not_subscribed';
  summary: NewsletterSummary;
  in_audience: boolean;
  suppressed: boolean;
  batch_draft_skip_reason: string | null;
  consent: NewsletterConsent | null;
  consents: NewsletterConsent[];
  suppressions: Suppression[];
}

export interface NewsletterGeneralSettings {
  store_consent_ip: boolean;
}

export interface SuppressionCheck {
  suppressed: boolean;
  reason: SuppressionReason | null;
  created_at: string | null;
}

export function personNewsletterKey(slug: string, personId: string) {
  return ['org', slug, 'people', personId, 'newsletter'] as const;
}

export function usePersonNewsletter(personId: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: personNewsletterKey(organization.slug, personId),
    queryFn: () =>
      api<PersonNewsletter>(
        orgPath(organization.slug, `/people/${encodeURIComponent(personId)}/newsletter`),
      ),
  });
}

function personPath(slug: string, personId: string, rest: string) {
  return orgPath(slug, `/people/${encodeURIComponent(personId)}/newsletter${rest}`);
}

export function optOut(slug: string, personId: string, note: string | null) {
  return api<PersonNewsletter>(personPath(slug, personId, '/opt-out'), {
    method: 'POST',
    json: { note },
  });
}

export function setExistingCustomer(
  slug: string,
  personId: string,
  body: { customer_since: string; opt_out_offered_at_collection: boolean },
) {
  return api<PersonNewsletter>(personPath(slug, personId, '/existing-customer'), {
    method: 'POST',
    json: body,
  });
}

export function endExistingCustomer(slug: string, personId: string) {
  return api<PersonNewsletter>(personPath(slug, personId, '/existing-customer'), {
    method: 'DELETE',
  });
}

export const SUPPRESSIONS_PAGE = 50;

export function suppressionsKey(slug: string, offset: number) {
  return ['org', slug, 'newsletter', 'suppressions', offset] as const;
}

export function useSuppressions(offset: number) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: suppressionsKey(organization.slug, offset),
    queryFn: () =>
      api<{ items: Suppression[]; total: number; limit: number; offset: number }>(
        orgPath(
          organization.slug,
          `/newsletter/suppressions?limit=${SUPPRESSIONS_PAGE}&offset=${offset}`,
        ),
      ),
  });
}

export function checkSuppression(slug: string, email: string) {
  return api<SuppressionCheck>(orgPath(slug, '/newsletter/suppressions/check'), {
    method: 'POST',
    json: { email },
  });
}

export function blockAddress(slug: string, email: string, note: string | null) {
  // An address already blocked gives back its live row: `already_suppressed`, nothing added.
  return api<{ suppression: Suppression; already_suppressed: boolean }>(
    orgPath(slug, '/newsletter/suppressions'),
    {
      method: 'POST',
      json: { email, note },
    },
  );
}

function generalKey(slug: string) {
  return ['org', slug, 'settings', 'newsletter', 'general'] as const;
}

export function useNewsletterGeneral() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: generalKey(organization.slug),
    queryFn: () =>
      api<{ settings: NewsletterGeneralSettings }>(
        orgPath(organization.slug, '/settings/newsletter/general'),
      ),
    select: (data) => data.settings,
  });
}

export function useSaveNewsletterGeneral() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return async (values: Partial<NewsletterGeneralSettings>) => {
    const saved = await api<{ settings: NewsletterGeneralSettings }>(
      orgPath(organization.slug, '/settings/newsletter/general'),
      { method: 'PUT', json: values },
    );
    queryClient.setQueryData(generalKey(organization.slug), saved);
    return saved.settings;
  };
}

/** After a change on the record page: the section, the record, lists and the timeline. */
export function useRefreshNewsletter() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return (personId: string, data?: PersonNewsletter) => {
    if (data) queryClient.setQueryData(personNewsletterKey(organization.slug, personId), data);
    return Promise.all([
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records'] }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'timeline'] }),
      queryClient.invalidateQueries({ queryKey: recordKey(organization.slug, 'person', personId) }),
    ]);
  };
}
