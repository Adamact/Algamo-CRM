import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** A website signup endpoint (#143). The secret is never part of it. */
export interface SignupEndpoint {
  id: string;
  name: string;
  /** Where the website's server posts. */
  url: string;
  consent_text: string;
  consent_text_version: number;
  /** The ESP's double-opt-in template (Brevo: a template id). */
  doi_template_ref: string;
  /** The website's "Tack, nu är du anmäld" page (https). */
  redirect_url: string;
  is_active: boolean;
  /** After "Skapa ny hemlighet", until when the previous secret still works. */
  previous_secret_valid_until: string | null;
  created_at: string;
  updated_at: string;
}

// A `type`, not an interface: it is sent as a JSON body.
export type SignupEndpointInput = {
  name: string;
  consent_text: string;
  doi_template_ref: string;
  redirect_url: string;
  is_active: boolean;
};

/** The answer of a create and of "Skapa ny hemlighet": the only time the secret is shown. */
export interface SignupEndpointWithSecret {
  endpoint: SignupEndpoint;
  secret: string;
}

export const SIGNUP_STATUSES = [
  'received',
  'doi_started',
  'confirmed',
  'expired',
  'rejected',
  'failed',
] as const;
export type SignupStatus = (typeof SIGNUP_STATUSES)[number];

/** One row of "Senaste anmälningar": never an address. */
export interface NewsletterSignup {
  id: string;
  status: SignupStatus;
  /** A short machine reason ("honeypot", "esp:unavailable"), never a value from the form. */
  error: string | null;
  received_at: string;
  processed_at: string | null;
  person_id: string | null;
  person_name: string | null;
}

const BASE = '/settings/newsletter/signup-endpoints';

/** The org's slug is part of every key, so another organization's data is never shown. */
export function signupEndpointsKey(slug: string) {
  return ['org', slug, 'settings', 'newsletter', 'signup-endpoints'] as const;
}

export function useSignupEndpoints() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: signupEndpointsKey(organization.slug),
    queryFn: () => api<{ endpoints: SignupEndpoint[] }>(orgPath(organization.slug, BASE)),
    select: (data) => data.endpoints,
  });
}

export function useRefreshSignupEndpoints() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: signupEndpointsKey(organization.slug) });
}

export function useSignups(endpointId: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...signupEndpointsKey(organization.slug), endpointId, 'signups'] as const,
    queryFn: () =>
      api<{ signups: NewsletterSignup[] }>(
        orgPath(organization.slug, `${BASE}/${encodeURIComponent(endpointId)}/signups`),
      ),
    select: (data) => data.signups,
  });
}

// Create and rotate answer with the secret: callers keep it in component state only and
// never put these answers in the query cache.
export function createSignupEndpoint(slug: string, input: SignupEndpointInput) {
  return api<SignupEndpointWithSecret>(orgPath(slug, BASE), { method: 'POST', json: input });
}

export function updateSignupEndpoint(
  slug: string,
  id: string,
  input: Partial<SignupEndpointInput>,
) {
  return api<{ endpoint: SignupEndpoint }>(orgPath(slug, `${BASE}/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: input,
  });
}

export function rotateSignupSecret(slug: string, id: string) {
  return api<SignupEndpointWithSecret>(
    orgPath(slug, `${BASE}/${encodeURIComponent(id)}/rotate-secret`),
    { method: 'POST' },
  );
}
