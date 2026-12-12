import type { DashboardFilters, DashboardPeriod, FunnelOptions } from '@/api/dashboard';
import { encodeFilters, type FilterItem } from '@/lib/filters';
import { orgPath } from '@/org/useOrg';

/**
 * Översikt's state lives in the URL, with Swedish parameter names like Följ upp idag:
 * `pipeline`, `ansvarig` (alla | jag | a user id), `period`, `fran`/`till` (Anpassad),
 * `visa` (antal | varde | viktat), `stangda=1` (Visa vunna/förlorade) and `tabell=1`; for
 * the funnel (#98) `rakna` (foretag | kontakt, "Räkna per") and `inkommande=1`.
 * Defaults are left out of the URL.
 */
export const PARAMS = {
  pipeline: 'pipeline',
  owner: 'ansvarig',
  period: 'period',
  from: 'fran',
  to: 'till',
  measure: 'visa',
  closed: 'stangda',
  table: 'tabell',
  unit: 'rakna',
  inbound: 'inkommande',
} as const;

export const PERIODS = {
  'denna-manad': 'this_month',
  'forra-manaden': 'last_month',
  'detta-kvartal': 'this_quarter',
  'i-ar': 'this_year',
  'senaste-12-manaderna': 'last_12_months',
  anpassad: 'custom',
} as const satisfies Record<string, DashboardPeriod>;
export type PeriodParam = keyof typeof PERIODS;
export const DEFAULT_PERIOD: PeriodParam = 'denna-manad';

export const MEASURES = { antal: 'count', varde: 'value', viktat: 'weighted' } as const;
export type MeasureParam = keyof typeof MEASURES;
export type Measure = (typeof MEASURES)[MeasureParam];

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export interface DashboardState {
  filters: DashboardFilters;
  ownerParam: string;
  periodParam: PeriodParam;
  measure: Measure;
  showClosed: boolean;
  asTable: boolean;
  funnel: FunnelOptions;
}

function dateParam(params: URLSearchParams, name: string): string | null {
  const value = params.get(name);
  return value && DATE_RE.test(value) ? value : null;
}

export function stateFrom(params: URLSearchParams): DashboardState {
  const ownerParam = params.get(PARAMS.owner) || 'alla';
  const rawPeriod = params.get(PARAMS.period) ?? DEFAULT_PERIOD;
  const periodParam: PeriodParam = Object.hasOwn(PERIODS, rawPeriod)
    ? (rawPeriod as PeriodParam)
    : DEFAULT_PERIOD;
  const rawMeasure = params.get(PARAMS.measure) ?? 'antal';
  const measureParam: MeasureParam = Object.hasOwn(MEASURES, rawMeasure)
    ? (rawMeasure as MeasureParam)
    : 'antal';
  return {
    filters: {
      pipelineId: params.get(PARAMS.pipeline) || null,
      owner: ownerParam === 'alla' ? 'all' : ownerParam === 'jag' ? 'me' : ownerParam,
      period: PERIODS[periodParam],
      from: dateParam(params, PARAMS.from),
      to: dateParam(params, PARAMS.to),
    },
    ownerParam,
    periodParam,
    measure: MEASURES[measureParam],
    showClosed: params.get(PARAMS.closed) === '1',
    asTable: params.get(PARAMS.table) === '1',
    funnel: {
      unit: params.get(PARAMS.unit) === 'kontakt' ? 'contact' : 'company',
      inbound: params.get(PARAMS.inbound) === '1',
    },
  };
}

/** `params` with `name` set to `value`, or without it when `value` is the default. */
export function withParam(
  params: URLSearchParams,
  name: string,
  value: string,
  fallback: string,
): URLSearchParams {
  const next = new URLSearchParams(params);
  if (value === fallback || value === '') next.delete(name);
  else next.set(name, value);
  return next;
}

/**
 * Affärer as a table filtered to one stage (and the Ansvarig of the dashboard): the
 * record table's URL overrides (#43), so the user's saved view stays as it is.
 */
export function dealsForStageUrl(
  slug: string,
  stage: { id: string; name: string },
  owner: string,
): string {
  const filters: FilterItem[] = [{ field: 'stage_id', op: 'is', value: stage.id }];
  if (owner === 'me') filters.push({ field: 'owner_user_id', op: 'me' });
  else if (owner !== 'all') filters.push({ field: 'owner_user_id', op: 'is', value: owner });
  const params = new URLSearchParams({ layout: 'table', f: encodeFilters(filters) });
  return `${orgPath(slug, '/deals')}?${params.toString()}`;
}

/** Följ upp idag for one member (or me / everybody), with Försenade fully expanded. */
export function followUpsUrl(slug: string, owner: string, overdue = false): string {
  const params = new URLSearchParams({
    ansvarig: owner === 'me' ? 'mina' : owner === 'all' ? 'alla' : owner,
  });
  if (overdue) params.set('sektion', 'forsenade');
  return `${orgPath(slug, '/follow-ups')}?${params.toString()}`;
}
