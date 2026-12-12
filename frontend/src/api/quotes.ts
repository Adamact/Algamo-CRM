import {
  keepPreviousData,
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useEffect } from 'react';

import type { FollowUpDraftResult } from '@/api/followUps';
import { api } from '@/lib/api';
import type { AmountInterval } from '@/lib/money';
import { orgPath, useOrg } from '@/org/useOrg';

/** Offerter (#119, #120): the quote and tier API. */

export const QUOTE_STATUSES = [
  'draft',
  'sent',
  'accepted',
  'rejected',
  'expired',
  'withdrawn',
] as const;
export type QuoteStatus = (typeof QUOTE_STATUSES)[number];

/** What a member can do to a quote's status (#121); `new_version` is **Ny version**. */
export type QuoteAction = 'send' | 'accept' | 'reject' | 'withdraw' | 'new_version';

export interface QuoteLink {
  id: string;
  name: string | null;
  deleted: boolean;
}

export interface Quote {
  id: string;
  quote_number: string;
  title: string;
  status: QuoteStatus;
  deal_id: string;
  deal: (QuoteLink & { stage: { name: string | null; category: string | null } }) | null;
  company_id: string;
  company: QuoteLink | null;
  contact_person_id: string | null;
  contact_person: QuoteLink | null;
  supersedes_quote_id: string | null;
  tier_id: string | null;
  tier: { id: string; name: string; is_active: boolean } | null;
  sponsorship_package_id: string | null;
  sponsorship_package: { id: string; name: string; is_active: boolean } | null;
  amount_minor: number | null;
  currency: string;
  billing_period: AmountInterval;
  value_description: string | null;
  invoice_volume_per_month: number | null;
  binding_months: number | null;
  valid_until: string | null;
  sent_at: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  owner_user_id: string | null;
  /** `active` is false when the owner has left the organization. */
  owner: { id: string; name: string; active: boolean } | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  deleted_at?: string | null;
  /** The quote this one is a new version of (#121). */
  supersedes?: { id: string; quote_number: string; deleted: boolean } | null;
  /** The newer version of this quote, once there is one (#121). */
  superseded_by?: { id: string; quote_number: string } | null;
  /** The status actions the server allows now, in order (#121). */
  allowed_actions?: QuoteAction[];
}

/** The editable fields, as `POST /quotes` and `PATCH /quotes/{id}` take them. */
export type QuoteValues = {
  title?: string;
  contact_person_id?: string | null;
  tier_id?: string | null;
  sponsorship_package_id?: string | null;
  amount_minor?: number | null;
  currency?: string;
  billing_period?: AmountInterval;
  value_description?: string | null;
  invoice_volume_per_month?: number | null;
  binding_months?: number | null;
  valid_until?: string | null;
  owner_user_id?: string | null;
  notes?: string | null;
};

export interface QuoteTier {
  id: string;
  name: string;
  description: string | null;
  default_amount_minor: number | null;
  currency: string;
  billing_period: AmountInterval;
  invoice_quota_per_month: number | null;
  binding_months: number | null;
  position: number;
  is_active: boolean;
  updated_at: string;
}

export type TierInput = {
  name?: string;
  description?: string | null;
  default_amount_minor?: number | null;
  currency?: string;
  billing_period?: AmountInterval;
  invoice_quota_per_month?: number | null;
  binding_months?: number | null;
  is_active?: boolean;
};

export interface QuoteSettings {
  default_validity_days: number;
  sent_stage_id: string | null;
  /** "Påminn om offert X arbetsdagar före sista giltighetsdag" (#121); 0 = the last day. */
  expiry_reminder_working_days: number;
}

/** The `/quotes` list filters (#120); every one is optional. */
export interface QuoteFilters {
  statuses: QuoteStatus[];
  tierId: string | null;
  ownerId: string | null;
  ownerMissing: boolean;
  validFrom: string | null;
  validTo: string | null;
  validWithinDays: number | null;
}

export const QUOTE_SORTS = [
  'quote_number',
  'title',
  'status',
  'amount_minor',
  'valid_until',
  'created_at',
] as const;
export type QuoteSort = (typeof QUOTE_SORTS)[number];

export interface QuoteOrder {
  sort: QuoteSort;
  desc: boolean;
}

export interface QuotePage {
  quotes: Quote[];
  next_cursor: string | null;
}

export const QUOTE_PAGE_SIZE = 50;

/** Every quote query of an organization starts with this, so one call refreshes them all. */
export function quotesKey(slug: string) {
  return ['org', slug, 'quotes'] as const;
}

export function quoteTiersKey(slug: string) {
  return ['org', slug, 'quote-tiers'] as const;
}

export function quoteSettingsKey(slug: string) {
  return ['org', slug, 'settings', 'quotes'] as const;
}

/** The `/quotes` query string for the filters and the order. */
export function quoteListParams(filters: QuoteFilters, order: QuoteOrder): URLSearchParams {
  const params = new URLSearchParams({ limit: String(QUOTE_PAGE_SIZE) });
  for (const status of filters.statuses) params.append('status', status);
  if (filters.tierId) params.set('tier_id', filters.tierId);
  if (filters.ownerId) params.set('owner_user_id', filters.ownerId);
  if (filters.ownerMissing) params.set('owner_missing', 'true');
  if (filters.validFrom) params.set('valid_until_from', filters.validFrom);
  if (filters.validTo) params.set('valid_until_to', filters.validTo);
  if (filters.validWithinDays !== null) {
    params.set('valid_within_days', String(filters.validWithinDays));
  }
  params.set('sort', order.sort);
  params.set('order', order.desc ? 'desc' : 'asc');
  return params;
}

/** `GET /quotes` page by page (keyset cursor). */
export function useQuotes(filters: QuoteFilters, order: QuoteOrder) {
  const { organization } = useOrg();
  const slug = organization.slug;
  return useInfiniteQuery({
    queryKey: [...quotesKey(slug), 'list', filters, order],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => {
      const params = quoteListParams(filters, order);
      if (pageParam) params.set('cursor', pageParam);
      return api<QuotePage>(orgPath(slug, `/quotes?${params.toString()}`));
    },
    getNextPageParam: (last) => last.next_cursor,
    placeholderData: keepPreviousData,
  });
}

/** A deal's or a company's quotes, newest first. */
export function useParentQuotes(parent: 'deal' | 'company', id: string) {
  const { organization } = useOrg();
  const slug = organization.slug;
  const path = parent === 'deal' ? 'deals' : 'companies';
  return useQuery({
    queryKey: [...quotesKey(slug), parent, id],
    queryFn: () =>
      api<{ quotes: Quote[] }>(orgPath(slug, `/${path}/${encodeURIComponent(id)}/quotes`)),
    select: (data) => data.quotes,
  });
}

export function useQuote(id: string | null) {
  const { organization } = useOrg();
  const slug = organization.slug;
  return useQuery({
    queryKey: [...quotesKey(slug), 'one', id],
    queryFn: () => api<{ quote: Quote }>(orgPath(slug, `/quotes/${encodeURIComponent(id ?? '')}`)),
    select: (data) => data.quote,
    enabled: id !== null,
    retry: false,
  });
}

export function createQuote(slug: string, body: QuoteValues & { deal_id: string }) {
  return api<{ quote: Quote }>(orgPath(slug, '/quotes'), { method: 'POST', json: body });
}

/** Saves the given fields if nobody changed the quote since `expectedUpdatedAt` (else 409). */
export function updateQuote(
  slug: string,
  id: string,
  values: QuoteValues,
  expectedUpdatedAt: string,
) {
  return api<{ quote: Quote }>(orgPath(slug, `/quotes/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: { values, expected_updated_at: expectedUpdatedAt },
  });
}

/** A status action on a quote (#121); `move_deal_to_won` is the answer to "Vunnen?". */
export type QuoteStatusChange = {
  action: Exclude<QuoteAction, 'new_version'>;
  expected_updated_at: string;
  /** Required to send an expired quote again: a new "Giltig till" after today. */
  valid_until?: string | null;
  /** **Orsak**, required to mark a quote as rejected. */
  reason?: string | null;
  move_deal_to_won?: boolean;
};

export function changeQuoteStatus(slug: string, id: string, change: QuoteStatusChange) {
  return api<{ quote: Quote; deal_moved: boolean }>(
    orgPath(slug, `/quotes/${encodeURIComponent(id)}/status`),
    { method: 'POST', json: change },
  );
}

/** **Ny version**: a draft copy that supersedes the quote (409 if it already has one). */
export function newQuoteVersion(slug: string, id: string, expectedUpdatedAt: string) {
  return api<{ quote: Quote }>(orgPath(slug, `/quotes/${encodeURIComponent(id)}/new-version`), {
    method: 'POST',
    json: { expected_updated_at: expectedUpdatedAt },
  });
}

/** **Förbered e-post** (#121): a draft to the Kontaktperson, never a send (R1). */
/** The PDF that goes with "Förbered e-post med offert" (#122). */
export interface QuoteDraftAttachment {
  id: string;
  file_name: string;
  version: number;
  download_url: string;
  /** False: the fallback cannot carry it, so the UI offers "Ladda ner PDF". */
  attached: boolean;
}

export interface QuoteDraftResult extends FollowUpDraftResult {
  attachment?: QuoteDraftAttachment | null;
}

export function prepareQuoteDraft(
  slug: string,
  id: string,
  openAnyway: boolean,
): Promise<QuoteDraftResult> {
  return api(orgPath(slug, `/quotes/${encodeURIComponent(id)}/draft`), {
    method: 'POST',
    json: { open_anyway: openAnyway },
  });
}

export function restoreQuote(slug: string, id: string) {
  return api<{ quote: Quote }>(orgPath(slug, `/quotes/${encodeURIComponent(id)}/restore`), {
    method: 'POST',
  });
}

/** After a quote changed: every quote list, the quote itself and the timelines. */
export function useRefreshQuotes() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: quotesKey(organization.slug) }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'timeline'] }),
    ]);
}

export function useQuoteTiers() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: quoteTiersKey(organization.slug),
    queryFn: () => api<{ tiers: QuoteTier[] }>(orgPath(organization.slug, '/quote-tiers')),
    select: (data) => data.tiers,
  });
}

export function createTier(slug: string, body: TierInput) {
  return api<{ tier: QuoteTier }>(orgPath(slug, '/quote-tiers'), { method: 'POST', json: body });
}

export function updateTier(slug: string, id: string, body: TierInput) {
  return api<{ tier: QuoteTier }>(orgPath(slug, `/quote-tiers/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: body,
  });
}

/** Only an unused tier can be deleted; one that quotes name answers 409 `tier_in_use`. */
export function deleteTier(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/quote-tiers/${encodeURIComponent(id)}`), { method: 'DELETE' });
}

export function reorderTiers(slug: string, ids: string[]) {
  return api<{ tiers: QuoteTier[] }>(orgPath(slug, '/quote-tiers/reorder'), {
    method: 'POST',
    json: { ids },
  });
}

/** Whether any live quote names the tier (the same rule as the API's `tier_in_use`). */
export async function tierInUse(slug: string, tierId: string): Promise<boolean> {
  const params = new URLSearchParams({ tier_id: tierId, limit: '1' });
  const page = await api<QuotePage>(orgPath(slug, `/quotes?${params.toString()}`));
  return page.quotes.length > 0;
}

export function useQuoteSettings() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: quoteSettingsKey(organization.slug),
    queryFn: () => api<QuoteSettings>(orgPath(organization.slug, '/settings/sections/quotes')),
  });
}

export function saveQuoteSettings(slug: string, values: Partial<QuoteSettings>) {
  return api<QuoteSettings>(orgPath(slug, '/settings/sections/quotes'), {
    method: 'PATCH',
    json: values,
  });
}

/**
 * Switching organization drops the other organizations' cached quotes and tiers, so no
 * list, tab or picker can show them again from the cache (#120).
 */
export function useForgetOtherOrgQuotes() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const slug = organization.slug;
  useEffect(() => {
    queryClient.removeQueries({
      predicate: (query) => {
        const [scope, owner, area] = query.queryKey;
        return scope === 'org' && owner !== slug && (area === 'quotes' || area === 'quote-tiers');
      },
    });
  }, [queryClient, slug]);
}

// --- The quote's PDF (#122) -------------------------------------------------------------

export interface QuoteAttachment {
  id: string;
  file_name: string;
  size_bytes: number;
  version: number;
  is_current: boolean;
  uploaded_by: { id: string; name: string | null } | null;
  created_at: string;
  deleted_at: string | null;
  /** Same-origin API path of the decrypted file (Content-Disposition: attachment). */
  download_url: string;
}

export interface QuoteAttachmentList {
  attachments: QuoteAttachment[];
}

export function quoteAttachmentsKey(slug: string, quoteId: string, includeDeleted = false) {
  return ['quote-attachments', slug, quoteId, includeDeleted] as const;
}

export function listQuoteAttachments(
  slug: string,
  quoteId: string,
  includeDeleted = false,
): Promise<QuoteAttachmentList> {
  const query = includeDeleted ? '?include_deleted=true' : '';
  return api(orgPath(slug, `/quotes/${encodeURIComponent(quoteId)}/attachments${query}`));
}

/** "Ladda upp PDF": the file itself is the body. `created: false` means "Filen är redan uppladdad". */
export function uploadQuoteAttachment(
  slug: string,
  quoteId: string,
  file: File,
): Promise<QuoteAttachmentList & { created: boolean; attachment_id: string }> {
  const name = encodeURIComponent(file.name);
  return api(
    orgPath(slug, `/quotes/${encodeURIComponent(quoteId)}/attachments?file_name=${name}`),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/pdf' },
      body: file,
    },
  );
}

export function deleteQuoteAttachment(slug: string, attachmentId: string): Promise<void> {
  return api(orgPath(slug, `/attachments/${encodeURIComponent(attachmentId)}`), {
    method: 'DELETE',
  });
}

export function restoreQuoteAttachment(
  slug: string,
  attachmentId: string,
): Promise<QuoteAttachmentList> {
  return api(orgPath(slug, `/attachments/${encodeURIComponent(attachmentId)}/restore`), {
    method: 'POST',
  });
}
