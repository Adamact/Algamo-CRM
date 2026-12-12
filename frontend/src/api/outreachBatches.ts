import { useQuery } from '@tanstack/react-query';

import type { BulkSelection } from '@/api/bulk';
import { fetchMailAccount, mailAccountKey } from '@/features/mail/api';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** Utskick (#144, #145): one personal Outlook draft per contact, never sent by the CRM. */

export type BatchStatus =
  'preview' | 'queued' | 'running' | 'completed' | 'completed_with_errors' | 'cancelled';
export type ItemStatus = 'pending' | 'creating' | 'created' | 'failed' | 'skipped';
export type SkipReason =
  | 'no_email'
  | 'do_not_contact'
  | 'not_interested'
  | 'suppressed'
  | 'deleted'
  | 'duplicate_in_batch'
  | 'open_draft_exists'
  | 'missing_variable'
  | 'excluded_by_user'
  | 'cancelled';

export const SKIP_REASONS: SkipReason[] = [
  'no_email',
  'do_not_contact',
  'not_interested',
  'suppressed',
  'deleted',
  'duplicate_in_batch',
  'open_draft_exists',
  'missing_variable',
  'excluded_by_user',
  'cancelled',
];

export type BatchEntity = 'person' | 'company';

/** Where the recipients come from: ticked rows, everything a filter matches, or a view. */
export type BatchSource =
  { entity: BatchEntity; selection: BulkSelection } | { savedViewId: string; viewName?: string };

export interface BatchCounts {
  included: number;
  skipped: number;
  missing: number;
  created: number;
  failed: number;
  pending: number;
}

export interface BatchItem {
  id: string;
  person: { id: string; name: string | null };
  to: string | null;
  subject: string | null;
  body_text: string | null;
  subject_overridden: boolean;
  body_overridden: boolean;
  missing: string[];
  excluded: boolean;
  skip_reason: SkipReason | null;
  status: ItemStatus;
  error: string | null;
  attempts: number;
  draft_id: string;
  draft: {
    id: string;
    status: string;
    sent_at: string | null;
    replied: boolean;
    /** The draft in the creator's own Outlook; null for everyone else. */
    url: string | null;
  } | null;
  follow_up_due: string | null;
}

export interface Batch {
  id: string;
  name: string;
  status: BatchStatus;
  source: 'selection' | 'saved_view';
  template_id: string | null;
  saved_view_id: string | null;
  subject: string;
  body: string;
  counts: Partial<BatchCounts>;
  created_by: { id: string; name: string | null };
  is_mine: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface BatchDetail extends Batch {
  items: BatchItem[];
}

export interface Recipient {
  person: { id: string; name: string | null };
  to: string | null;
  skip_reason: SkipReason | null;
}

export interface BatchText {
  template_id?: string | null;
  subject?: string;
  body?: string;
  name?: string;
}

export const outreachKey = (slug: string) => ['org', slug, 'outreach-batches'] as const;

function sourceBody(source: BatchSource): Record<string, unknown> {
  if ('savedViewId' in source) return { saved_view_id: source.savedViewId };
  return { entity_type: source.entity, ...source.selection };
}

export function checkRecipients(
  slug: string,
  source: BatchSource,
): Promise<{ recipients: Recipient[]; max: number }> {
  return api(orgPath(slug, '/outreach-batches/recipients'), {
    method: 'POST',
    json: sourceBody(source),
  });
}

export async function createBatch(
  slug: string,
  source: BatchSource,
  text: BatchText,
): Promise<BatchDetail> {
  const answer = await api<{ batch: BatchDetail }>(orgPath(slug, '/outreach-batches'), {
    method: 'POST',
    json: { ...sourceBody(source), ...text },
  });
  return answer.batch;
}

export function updateItem(
  slug: string,
  batchId: string,
  itemId: string,
  changes: { subject_override?: string | null; body_override?: string | null; excluded?: boolean },
): Promise<{ item: BatchItem; counts: BatchCounts }> {
  return api(orgPath(slug, `/outreach-batches/${batchId}/items/${itemId}`), {
    method: 'PATCH',
    json: changes,
  });
}

async function action(slug: string, batchId: string, name: string): Promise<BatchDetail> {
  const answer = await api<{ batch: BatchDetail }>(
    orgPath(slug, `/outreach-batches/${batchId}/${name}`),
    { method: 'POST' },
  );
  return answer.batch;
}

export const startBatch = (slug: string, id: string) => action(slug, id, 'start');
export const cancelBatch = (slug: string, id: string) => action(slug, id, 'cancel');
export const retryFailed = (slug: string, id: string) => action(slug, id, 'retry-failed');

export function deleteBatch(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/outreach-batches/${id}`), { method: 'DELETE' });
}

export function useBatches(mine: boolean) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...outreachKey(organization.slug), 'list', mine],
    queryFn: () =>
      api<{ batches: Batch[] }>(
        orgPath(organization.slug, `/outreach-batches${mine ? '?mine=true' : ''}`),
      ).then((answer) => answer.batches),
  });
}

export const ACTIVE: BatchStatus[] = ['queued', 'running'];
export const POLL_MS = 2000;

/** The batch with its items; polled every 2 s while the drafts are being made. */
export function useBatch(batchId: string | undefined) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...outreachKey(organization.slug), 'detail', batchId],
    queryFn: () =>
      api<{ batch: BatchDetail }>(orgPath(organization.slug, `/outreach-batches/${batchId}`)).then(
        (answer) => answer.batch,
      ),
    enabled: Boolean(batchId),
    retry: false,
    refetchInterval: (query) =>
      query.state.data && ACTIVE.includes(query.state.data.status) ? POLL_MS : false,
  });
}

/** Whether the member has an Outlook mailbox in use in this organization: batches need one. */
export function useOutlookReady() {
  const { organization } = useOrg();
  const card = useQuery({
    queryKey: mailAccountKey(organization.slug),
    queryFn: () => fetchMailAccount(organization.slug),
    staleTime: 60_000,
  });
  const data = card.data;
  return {
    loading: card.isLoading,
    ready: Boolean(
      data &&
      data.linked_here &&
      !data.needs_reauth &&
      data.account?.provider === 'microsoft' &&
      data.state === 'connected',
    ),
  };
}
