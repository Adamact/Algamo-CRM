import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import type { PersonCompany } from '@/api/people';
import type { QuoteStatus } from '@/api/quotes';
import { api } from '@/lib/api';
import type { AmountInterval } from '@/lib/money';
import { localizePipeline } from '@/lib/systemValues';
import { orgPath, useOrg } from '@/org/useOrg';

export interface Stage {
  id: string;
  key: string;
  name: string;
  category: 'open' | 'won' | 'lost';
  probability: number | null;
  color: string | null;
  position: number;
  /** Seeded by a template and not renamed (#134); `name` is already in the UI language. */
  system_key?: string | null;
}

export interface Pipeline {
  id: string;
  name: string;
  kind: 'sales' | 'sponsorship';
  is_default: boolean;
  currency: string;
  stages: Stage[];
  system_key?: string | null;
}

export interface DealLink {
  id: string;
  name: string | null;
  /** In the Papperskorg: the chip says "(borttaget)". */
  deleted: boolean;
  /** "Kontakta inte" (#111), for the contact of a deal. */
  do_not_contact?: boolean;
  /** "Spärrad för utskick" (#139): a marketing suppression hits the deal's contact. */
  newsletter_suppressed?: boolean;
}

export interface Deal {
  id: string;
  name: string;
  pipeline_id: string;
  pipeline_name: string | null;
  stage_id: string;
  stage: {
    id: string;
    name: string | null;
    key: string | null;
    category: Stage['category'] | null;
    probability: number | null;
  };
  amount_minor: number | null;
  currency: string;
  amount_interval: AmountInterval;
  annualized_minor: number | null;
  expected_close_date: string | null;
  probability: number | null;
  /** Nästa uppföljning (#93): the earliest open follow-up's due date (YYYY-MM-DD). */
  next_follow_up_date?: string | null;
  /** The kanban board's cards (#121): the deal's latest live offert. */
  latest_quote?: {
    id: string;
    quote_number: string;
    status: QuoteStatus;
    amount_minor: number | null;
    currency: string;
    billing_period: AmountInterval;
  } | null;
  effective_probability: number | null;
  company_id: string | null;
  company: PersonCompany | null;
  primary_contact_id: string | null;
  primary_contact: DealLink | null;
  stage_changed_at: string;
  closed_at: string | null;
  lost_reason: string | null;
  description: string | null;
  position: string;
  owner_user_id: string | null;
  owner: { id: string; name: string; active: boolean; read_only: boolean } | null;
  /** Sponsorship deals (#49). */
  pipeline_kind?: 'sales' | 'sponsorship' | null;
  season?: string | null;
  sponsorship_package_id?: string | null;
  sponsorship_package?: { id: string; name: string; is_active: boolean } | null;
  /** While > 0 the amount is the contributions' sum and read-only. */
  contribution_count?: number;
  created_at: string;
  updated_at: string;
}

export type DealValues = {
  /** The organization's custom fields (#47), on create: {key: value}. */
  custom_fields?: Record<string, unknown>;
  name: string;
  pipeline_id: string | null;
  stage_id: string | null;
  company_id: string | null;
  primary_contact_id: string | null;
  amount_minor: number | null;
  currency: string | null;
  amount_interval: AmountInterval;
  expected_close_date: string | null;
  probability: number | null;
  owner_user_id: string | null;
  lost_reason: string | null;
  description: string | null;
  sponsorship_package_id?: string | null;
  season?: string | null;
};

export interface DealAnswer {
  deal: Deal;
  /** e.g. `contact_other_company`: shown, never blocking. */
  warnings: string[];
}

export const PAGE_SIZE = 50;

export function usePipelines() {
  const { organization } = useOrg();
  const { t } = useTranslation();
  // Seeded pipelines and stages in the UI language (#134).
  const select = useCallback(
    (data: { pipelines: Pipeline[] }) => data.pipelines.map((p) => localizePipeline(t, p)),
    [t],
  );
  return useQuery({
    queryKey: ['org', organization.slug, 'pipelines'],
    queryFn: () => api<{ pipelines: Pipeline[] }>(orgPath(organization.slug, '/pipelines')),
    select,
    staleTime: 60_000,
  });
}

function dealsKey(slug: string) {
  return ['org', slug, 'deals'] as const;
}

export function useDeals(q: string, offset: number) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...dealsKey(organization.slug), 'list', q, offset],
    queryFn: () => {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (q.trim()) params.set('q', q.trim());
      return api<{ deals: Deal[]; total: number }>(
        orgPath(organization.slug, `/deals?${params.toString()}`),
      );
    },
    placeholderData: keepPreviousData,
  });
}

export function useRefreshDeals() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  // The record table (#38) lists the same rows.
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: dealsKey(organization.slug) }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records', 'deal'] }),
    ]);
}

function dealPath(slug: string, id: string, rest = ''): string {
  return orgPath(slug, `/deals/${encodeURIComponent(id)}${rest}`);
}

export function createDeal(slug: string, values: DealValues): Promise<DealAnswer> {
  return api(orgPath(slug, '/deals'), { method: 'POST', json: values });
}

export function saveDeal(
  slug: string,
  id: string,
  values: DealValues,
  expectedUpdatedAt: string,
): Promise<DealAnswer> {
  return api(dealPath(slug, id), {
    method: 'PATCH',
    json: { values, expected_updated_at: expectedUpdatedAt },
  });
}

export function moveDeal(
  slug: string,
  deal: Pick<Deal, 'id' | 'updated_at'>,
  stageId: string,
  extra: { after_id?: string; before_id?: string; lost_reason?: string | null } = {},
): Promise<DealAnswer> {
  return api(dealPath(slug, deal.id, '/move'), {
    method: 'POST',
    json: { stage_id: stageId, expected_updated_at: deal.updated_at, ...extra },
  });
}
