import type { EntityField } from '@/api/meta';
import {
  decodeFilters,
  decodeSort,
  type FilterItem,
  OPERATORS,
  type SortItem,
} from '@/lib/filters';

/**
 * The saved view config, version 1 (#43); the Python twin is crm.kunder.view_config.
 * The table's URL state uses the same pieces, so `Uppdatera vy` is a straight copy.
 * An empty `columns` list means the table's default columns.
 */
export interface ViewColumn {
  key: string;
  width?: number;
  visible?: boolean;
}

export interface ViewConfig {
  version: 1;
  search?: string;
  filters?: FilterItem[];
  sorts?: SortItem[];
  columns?: ViewColumn[];
  /** Deals (#45): the table or the kanban board, its pipeline and `Visa stängda`. */
  layout?: Layout;
  pipeline_id?: string;
  show_closed?: boolean;
}

export type Layout = 'table' | 'kanban';

/** The table state a config describes (or the URL overrides). */
export interface TableState {
  search: string;
  filters: FilterItem[];
  sorts: SortItem[];
  columns: string[];
  layout: Layout;
  /** The board's pipeline; null: the default pipeline. */
  pipelineId: string | null;
  showClosed: boolean;
}

export function emptyConfig(): ViewConfig {
  return { version: 1, search: '', filters: [], sorts: [], columns: [] };
}

/**
 * Drops filters, sorts and columns whose field is gone or deactivated (or whose operator
 * the field no longer takes); `dropped` says whether anything went, for the notice.
 */
export function sanitizeConfig(
  config: ViewConfig | undefined,
  fields: EntityField[],
): { config: ViewConfig; dropped: boolean } {
  const byName = new Map(fields.map((f) => [f.name, f]));
  const source = config ?? emptyConfig();
  const filters = (source.filters ?? []).filter((f) => {
    const field = byName.get(f.field);
    const kind = field?.filter_kind;
    return Boolean(field?.filterable && kind && OPERATORS[kind].includes(f.op));
  });
  const sorts = (source.sorts ?? []).filter((s) => byName.get(s.field)?.sortable);
  const columns = (source.columns ?? []).filter((c) => byName.has(c.key));
  const dropped =
    filters.length !== (source.filters ?? []).length ||
    sorts.length !== (source.sorts ?? []).length ||
    columns.length !== (source.columns ?? []).length;
  return { config: { ...source, filters, sorts, columns }, dropped };
}

export function stateOf(config: ViewConfig, defaultColumns: string[]): TableState {
  const visible = (config.columns ?? []).filter((c) => c.visible !== false).map((c) => c.key);
  return {
    search: config.search ?? '',
    filters: config.filters ?? [],
    sorts: config.sorts ?? [],
    columns: visible.length ? visible : defaultColumns,
    layout: config.layout ?? 'table',
    pipelineId: config.pipeline_id ?? null,
    showClosed: config.show_closed ?? false,
  };
}

export function widthsOf(config: ViewConfig): Record<string, number> {
  return Object.fromEntries(
    (config.columns ?? []).filter((c) => c.width).map((c) => [c.key, c.width as number]),
  );
}

/**
 * The view's state with the URL's overrides on top: `q`, `f`, `s`, `c`, and for the deals
 * board `layout` (`table` | `kanban`), `pipeline` (an id) and `closed` (`1` | `0`).
 */
export function withOverrides(base: TableState, params: URLSearchParams): TableState {
  const layout = params.get('layout');
  return {
    search: params.has('q') ? (params.get('q') ?? '') : base.search,
    filters: params.has('f') ? decodeFilters(params.get('f')) : base.filters,
    sorts: params.has('s') ? decodeSort(params.get('s')) : base.sorts,
    columns: params.has('c') ? (params.get('c') ?? '').split(',').filter(Boolean) : base.columns,
    layout: layout === 'kanban' || layout === 'table' ? layout : base.layout,
    pipelineId: params.has('pipeline') ? params.get('pipeline') || null : base.pipelineId,
    showClosed: params.has('closed') ? params.get('closed') === '1' : base.showClosed,
  };
}

function normalFilters(filters: FilterItem[]) {
  return JSON.stringify(
    filters.map(({ field, op, value }) => ({ field, op, value: value ?? null })),
  );
}

/** Which pieces differ from the saved view (each is then an override in the URL). */
export function differs(base: TableState, current: TableState) {
  return {
    q: current.search.trim() !== base.search.trim(),
    f: normalFilters(current.filters) !== normalFilters(base.filters),
    s: JSON.stringify(current.sorts) !== JSON.stringify(base.sorts),
    c: current.columns.join(',') !== base.columns.join(','),
    layout: current.layout !== base.layout,
    pipeline: current.pipelineId !== base.pipelineId,
    closed: current.showClosed !== base.showClosed,
  };
}

export function isDirty(base: TableState, current: TableState): boolean {
  return Object.values(differs(base, current)).some(Boolean);
}

/** The config to save for the current state, keeping column widths. */
export function configOf(
  state: TableState,
  widths: Record<string, number>,
  previous?: ViewConfig,
): ViewConfig {
  // The pipeline is set again below only when one is chosen.
  const rest: ViewConfig = { ...(previous ?? emptyConfig()) };
  delete rest.pipeline_id;
  return {
    ...rest,
    version: 1,
    layout: state.layout,
    ...(state.pipelineId ? { pipeline_id: state.pipelineId } : {}),
    show_closed: state.showClosed,
    search: state.search.trim(),
    filters: state.filters,
    sorts: state.sorts,
    columns: state.columns.map((key) => {
      const width = widths[key];
      if (!width) return { key, visible: true };
      return { key, width: Math.min(1200, Math.max(40, Math.round(width))), visible: true };
    }),
  };
}
