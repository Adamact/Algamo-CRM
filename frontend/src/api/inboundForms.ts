import { useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** An Inkommande formulär endpoint (#123). The secret is never part of it. */
export interface InboundEndpoint {
  id: string;
  name: string;
  /** Where the website's backend posts. */
  url: string;
  target_pipeline_id: string;
  target_stage_id: string;
  default_owner_user_id: string | null;
  /** The Ansvarig left the organization: leads go to the first admin until a new one is set. */
  owner_left: boolean;
  is_active: boolean;
  /** After "Skapa ny hemlighet", until when the previous secret still works. */
  previous_secret_valid_until: string | null;
  created_at: string;
  updated_at: string;
}

// A `type`, not an interface: it is sent as a JSON body.
export type InboundEndpointInput = {
  name: string;
  target_pipeline_id: string;
  target_stage_id: string | null;
  default_owner_user_id: string | null;
  is_active: boolean;
};

/** The answer of a create and of "Skapa ny hemlighet": the only time the secret is shown. */
export interface EndpointWithSecret {
  endpoint: InboundEndpoint;
  secret: string;
}

export const SUBMISSION_STATUSES = [
  'received',
  'created',
  'updated',
  'duplicate',
  'rejected',
  'failed',
] as const;
export type SubmissionStatus = (typeof SUBMISSION_STATUSES)[number];

export interface RecordLink {
  id: string;
  name: string;
}

export interface InboundSubmission {
  id: string;
  received_at: string;
  processed_at: string | null;
  status: SubmissionStatus;
  /** A short machine reason ("email_suppressed"), never a value from the form. */
  error: string | null;
  can_retry: boolean;
  company: RecordLink | null;
  person: RecordLink | null;
  deal: RecordLink | null;
}

const BASE = '/settings/inbound-forms';

export function inboundFormsKey(slug: string) {
  return ['org', slug, 'settings', 'inbound-forms'] as const;
}

export function useInboundEndpoints() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: inboundFormsKey(organization.slug),
    queryFn: () => api<{ endpoints: InboundEndpoint[] }>(orgPath(organization.slug, BASE)),
    select: (data) => data.endpoints,
  });
}

export function useRefreshInboundEndpoints() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: inboundFormsKey(organization.slug) });
}

export function useInboundSubmissions(endpointId: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...inboundFormsKey(organization.slug), endpointId, 'submissions'],
    queryFn: () =>
      api<{ submissions: InboundSubmission[] }>(
        orgPath(organization.slug, `${BASE}/${encodeURIComponent(endpointId)}/submissions`),
      ),
    select: (data) => data.submissions,
  });
}

export function createInboundEndpoint(
  slug: string,
  input: InboundEndpointInput,
): Promise<EndpointWithSecret> {
  return api(orgPath(slug, BASE), { method: 'POST', json: input });
}

export function updateInboundEndpoint(
  slug: string,
  id: string,
  changes: Partial<InboundEndpointInput>,
): Promise<{ endpoint: InboundEndpoint }> {
  return api(orgPath(slug, `${BASE}/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: changes,
  });
}

export function rotateInboundSecret(slug: string, id: string): Promise<EndpointWithSecret> {
  return api(orgPath(slug, `${BASE}/${encodeURIComponent(id)}/rotate-secret`), {
    method: 'POST',
  });
}

export function retryInboundSubmission(
  slug: string,
  endpointId: string,
  submissionId: string,
): Promise<{ id: string; status: SubmissionStatus }> {
  return api(
    orgPath(
      slug,
      `${BASE}/${encodeURIComponent(endpointId)}/submissions/${encodeURIComponent(submissionId)}/retry`,
    ),
    { method: 'POST' },
  );
}
