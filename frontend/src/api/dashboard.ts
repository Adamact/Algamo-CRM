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
  /** Seeded by a template and not renamed (#134). */
  system_key?: string | null;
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
  system_key?: string | null;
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

/* Tratt (#98): the funnel, the reply rate and Per källa. */

export type FunnelUnit = 'company' | 'contact';
export type FunnelStepKey = 'contacted' | 'replied' | 'meeting' | 'offer' | 'won';
export const FUNNEL_STEPS: FunnelStepKey[] = ['contacted', 'replied', 'meeting', 'offer', 'won'];
export const FUNNEL_UNITS: FunnelUnit[] = ['company', 'contact'];

/** "Räkna per" and "Inkludera inkommande leads", on top of the shared filters. */
export interface FunnelOptions {
  unit: FunnelUnit;
  inbound: boolean;
}

export interface FunnelStep {
  key: FunnelStepKey;
  count: number;
  /** Share of Kontaktade and of the step before (0–1); null when hidden or undefined. */
  of_top: number | null;
  of_previous: number | null;
}

export interface Funnel {
  pipeline: DashboardPipeline | null;
  period: { key: DashboardPeriod; start: string; end: string };
  unit: FunnelUnit;
  include_inbound: boolean;
  last_step_label: string;
  min_units: number;
  enough_data: boolean;
  steps: FunnelStep[];
  reply_rate: number | null;
}

export interface FunnelUnitRow {
  type: 'company' | 'person';
  id: string;
  name: string;
  inbound: boolean;
  since: string;
}

export interface FunnelUnits {
  step: FunnelStepKey;
  total: number;
  truncated: boolean;
  units: FunnelUnitRow[];
}

export type AttemptKey = 'first' | 'follow_up_1' | 'follow_up_2' | 'follow_up_3_plus';

export interface AttemptBucket {
  key: AttemptKey;
  reached: number;
  replied: number;
  rate: number | null;
}

export interface ReplyRate {
  contacted: number;
  replied: number;
  min_units: number;
  enough_data: boolean;
  reply_rate: number | null;
  attempts: AttemptBucket[];
  median_working_days: number | null;
  replies_measured: number;
}

export interface SourceRow {
  /** The lead source option's value; null: "Okänd". */
  value: string | null;
  label: string | null;
  /** Seeded and not renamed (#134): shown as `systemValues.<system_key>`. */
  system_key?: string | null;
  contacted: number;
  replied: number;
  meeting: number;
  offer: number;
  won: number;
  reply_rate: number | null;
}

export interface LeadSources {
  available: boolean;
  last_step_label: string;
  min_units: number;
  rows: SourceRow[];
  total: SourceRow;
}

function funnelQuery(filters: DashboardFilters, options: FunnelOptions, extra = ''): string {
  const params = new URLSearchParams(query(filters));
  if (options.unit !== 'company') params.set('unit', options.unit);
  if (options.inbound) params.set('inbound', 'true');
  return `${params.toString()}${extra}`;
}

export function funnelKey(
  slug: string,
  what: string,
  filters: DashboardFilters,
  options: FunnelOptions,
) {
  return ['org', slug, 'dashboard', what, filters, options] as const;
}

export function fetchFunnel(
  slug: string,
  filters: DashboardFilters,
  options: FunnelOptions,
): Promise<Funnel> {
  return api(orgPath(slug, `/dashboard/funnel?${funnelQuery(filters, options)}`));
}

export function fetchFunnelUnits(
  slug: string,
  filters: DashboardFilters,
  options: FunnelOptions,
  step: FunnelStepKey,
): Promise<FunnelUnits> {
  return api(
    orgPath(slug, `/dashboard/funnel/units?${funnelQuery(filters, options, `&step=${step}`)}`),
  );
}

export function fetchReplyRate(
  slug: string,
  filters: DashboardFilters,
  options: FunnelOptions,
): Promise<ReplyRate> {
  return api(orgPath(slug, `/dashboard/reply-rate?${funnelQuery(filters, options)}`));
}

export function fetchLeadSources(
  slug: string,
  filters: DashboardFilters,
  options: FunnelOptions,
): Promise<LeadSources> {
  return api(orgPath(slug, `/dashboard/lead-sources?${funnelQuery(filters, options)}`));
}

/* Inställningar → Översikt → Tratt (#98). */

export type FunnelStepValue = 'meeting' | 'offer' | 'won';

export interface FunnelSettingsStage {
  id: string;
  name: string;
  category: 'open' | 'won' | 'lost';
  funnel_step: FunnelStepValue | null;
}

export interface FunnelSettings {
  /** The settings row's id once saved (null while the defaults apply). */
  id: string | null;
  last_step_label: string;
  updated_at: string | null;
  updated_by: { id: string; name: string } | null;
  can_edit: boolean;
  pipelines: {
    id: string;
    name: string;
    kind: 'sales' | 'sponsorship';
    stages: FunnelSettingsStage[];
  }[];
}

// A type, not an interface: the request body must be a plain record.
export type FunnelSettingsInput = {
  last_step_label: string;
  stages: { stage_id: string; funnel_step: FunnelStepValue | null }[];
  expected_updated_at: string | null;
};

export function funnelSettingsKey(slug: string) {
  return ['org', slug, 'settings', 'dashboard', 'funnel'] as const;
}

export function fetchFunnelSettings(slug: string): Promise<FunnelSettings> {
  return api(orgPath(slug, '/settings/dashboard/funnel'));
}

export function saveFunnelSettings(
  slug: string,
  body: FunnelSettingsInput,
): Promise<FunnelSettings> {
  return api(orgPath(slug, '/settings/dashboard/funnel'), { method: 'PUT', json: body });
}
