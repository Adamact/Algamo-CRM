/**
 * Typed record filters (#38): the TypeScript twin of src/crm/records/filters.py. Reused by
 * saved views (#43), bulk actions (#44) and the kanban (#45).
 */

export type FilterKind =
  'text' | 'select' | 'tags' | 'number' | 'date' | 'user' | 'relation' | 'boolean';

export interface FilterItem {
  field: string;
  op: string;
  value?: unknown;
  /** Display text for ids (a company, a member); never sent to the server. */
  label?: string;
}

/**
 * "Visa importerade kunder" (#60): the records an import created or updated, from the
 * list's `?import=<batch id>`. Not a field: the server resolves it through the import's
 * rows in the caller's organization.
 */
export const IMPORT_BATCH_FIELD = 'import_batch';

export function importBatchFilter(batchId: string): FilterItem {
  return { field: IMPORT_BATCH_FIELD, op: 'is', value: batchId };
}

export const OPERATORS: Record<FilterKind, readonly string[]> = {
  text: ['contains', 'not_contains', 'is', 'empty', 'not_empty'],
  select: ['any_of', 'none_of', 'empty', 'not_empty'],
  tags: ['any_of', 'none_of', 'empty', 'not_empty'],
  number: ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'empty'],
  date: ['is', 'before', 'after', 'today', 'overdue', 'last_days', 'next_days', 'empty'],
  user: ['is', 'me', 'empty', 'inactive', 'no_active'],
  relation: ['is', 'empty'],
  boolean: ['true', 'false'],
};

/** Operators that take no value. */
export const NO_VALUE = new Set([
  'empty',
  'not_empty',
  'today',
  'overdue',
  'me',
  'inactive',
  'no_active',
  'true',
  'false',
]);

/** Catalogue keys of the operator labels ("innehåller", "är någon av", …). */
export const OPERATOR_KEYS = {
  contains: 'recordTable.ops.contains',
  not_contains: 'recordTable.ops.not_contains',
  is: 'recordTable.ops.is',
  empty: 'recordTable.ops.empty',
  not_empty: 'recordTable.ops.not_empty',
  any_of: 'recordTable.ops.any_of',
  none_of: 'recordTable.ops.none_of',
  eq: 'recordTable.ops.eq',
  ne: 'recordTable.ops.ne',
  gt: 'recordTable.ops.gt',
  gte: 'recordTable.ops.gte',
  lt: 'recordTable.ops.lt',
  lte: 'recordTable.ops.lte',
  before: 'recordTable.ops.before',
  after: 'recordTable.ops.after',
  today: 'recordTable.ops.today',
  overdue: 'recordTable.ops.overdue',
  last_days: 'recordTable.ops.last_days',
  next_days: 'recordTable.ops.next_days',
  me: 'recordTable.ops.me',
  inactive: 'recordTable.ops.inactive',
  no_active: 'recordTable.ops.no_active',
  true: 'recordTable.ops.true',
  false: 'recordTable.ops.false',
} as const;

export type Operator = keyof typeof OPERATOR_KEYS;

/** Operators only a deadline field offers (#93 Nästa uppföljning: "Försenad"). */
const DUE_ONLY = new Set(['overdue']);
const EMPTY_OPS = new Set(['empty', 'not_empty']);

/** The operators a field offers: its kind's, without "Försenad" unless it is a deadline. */
export function operatorsFor(field: {
  filter_kind?: FilterKind | null;
  due?: boolean;
  always_set?: boolean;
}) {
  const all = OPERATORS[field.filter_kind ?? 'text'];
  return all.filter(
    (op) =>
      (field.due || !DUE_ONLY.has(op)) &&
      // A field every row has a value in (Nyhetsbrev): "är tom" would never match.
      !(field.always_set && EMPTY_OPS.has(op)),
  );
}

export function isOperator(op: string): op is Operator {
  return Object.hasOwn(OPERATOR_KEYS, op);
}

/** The `filters` query parameter: compact JSON, safe in a URL once encoded. */
export function encodeFilters(filters: FilterItem[]): string {
  return JSON.stringify(
    filters.map(({ field, op, value }) =>
      NO_VALUE.has(op) || value === undefined ? { field, op } : { field, op, value },
    ),
  );
}

/** Filters from a URL parameter; anything malformed is dropped rather than thrown. */
export function decodeFilters(raw: string | null): FilterItem[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is FilterItem =>
        typeof item === 'object' &&
        item !== null &&
        typeof (item as FilterItem).field === 'string' &&
        typeof (item as FilterItem).op === 'string',
    );
  } catch {
    return [];
  }
}

export interface SortItem {
  field: string;
  desc: boolean;
}

export function encodeSort(sorts: SortItem[]): string {
  return sorts.map((s) => `${s.field}:${s.desc ? 'desc' : 'asc'}`).join(',');
}

export function decodeSort(raw: string | null): SortItem[] {
  if (!raw) return [];
  return raw
    .split(',')
    .map((part) => part.split(':'))
    .filter(([field]) => Boolean(field))
    .map(([field, dir]) => ({ field: field ?? '', desc: dir === 'desc' }))
    .slice(0, 3);
}

/** Header click: ascending → descending → none, as the primary sort. */
export function cycleSort(sorts: SortItem[], field: string): SortItem[] {
  const current = sorts.find((s) => s.field === field);
  const rest = sorts.filter((s) => s.field !== field);
  if (!current) return [{ field, desc: false }, ...rest].slice(0, 3);
  if (!current.desc) return [{ field, desc: true }, ...rest];
  return rest;
}
