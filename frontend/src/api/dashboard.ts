import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/* Översikt (#97): the KPI tiles, Pipeline per steg and Försenade uppföljningar per användare. */

export type DashboardPeriod =
  'this_month' | 'last_month' | 'this_quarter' | 'this_year' | 'last_12_months' | 'custom';

/** The filter bar as the API takes it (`owner`: `all`, `me` or a member's user id). */
export interface DashboardFilters {
  pipelineId: string | null;
  owner: string;
  period: DashboardPeriod;
  /** Inclusive dates (`YYYY-MM-DD`), only for `custom`. */
  from: string | null;
  to: string | null;
}

export interface DashboardPipeline {
  id: string;
  name: string;
  kind: 'sales' | 'sponsorship';
  currency: string;
}

/** Deals counted but left out of a sum: another currency than the pipeline's. */
export interface CurrencyCount {
  currency: string;
  count: number;
}

export interface DashboardKpis {
  pipeline: DashboardPipeline | null;
  period: { key: DashboardPeriod; start: string; end: string };
  open_value_minor: number;
  open_count: number;
  open_other_currency: CurrencyCount[];
  won_value_minor: number;
  won_count: number;
  won_other_currency: CurrencyCount[];
  follow_ups_overdue: number;
  follow_ups_today: number;
}

export interface StageBar {
  id: string;
  key: string;
  name: string;
  category: 'open' | 'won' | 'lost';
  probability: number | null;
  color: string | null;
  count: number;
  value_minor: number;
  weighted_minor: number;
  other_currency: CurrencyCount[];
}

export interface PipelineByStage {
  pipeline: DashboardPipeline | null;
  /** Won and lost stages count deals closed within this many days. */
  closed_days: number;
  stages: StageBar[];
}

export interface MemberOverdue {
  user_id: string;
  name: string;
  initials: string;
  /** false: deactivated or no longer allowed to own records ("Inaktiv"). */
  active: boolean;
  overdue: number;
  oldest_working_days: number | null;
  today: number;
  overdue_tasks: number;
}

export interface OverdueByMember {
  today: string;
  members: MemberOverdue[];
}

export function dashboardKey(slug: string, what: string, filters: DashboardFilters) {
  return ['org', slug, 'dashboard', what, filters] as const;
}

function query(filters: DashboardFilters): string {
  const params = new URLSearchParams();
  if (filters.pipelineId) params.set('pipeline_id', filters.pipelineId);
  params.set('owner', filters.owner);
  params.set('period', filters.period);
  if (filters.period === 'custom') {
    if (filters.from) params.set('from', filters.from);
    if (filters.to) params.set('to', filters.to);
  }
  return params.toString();
}

export function fetchKpis(slug: string, filters: DashboardFilters): Promise<DashboardKpis> {
  return api(orgPath(slug, `/dashboard/kpis?${query(filters)}`));
}

export function fetchPipelineByStage(
  slug: string,
  filters: DashboardFilters,
): Promise<PipelineByStage> {
  return api(orgPath(slug, `/dashboard/pipeline?${query(filters)}`));
}

export function fetchOverdueByMember(
  slug: string,
  filters: DashboardFilters,
): Promise<OverdueByMember> {
  return api(orgPath(slug, `/dashboard/overdue-by-member?${query(filters)}`));
}
