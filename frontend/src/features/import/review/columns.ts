import type {
  ImportEntity,
  ImportSource,
  ImportTargetField,
  ImportTargets,
  StagedRow,
} from '@/api/imports';
import type { TargetsByShape } from '@/features/import/mapping/targetsQuery';
import { intlLocale } from '@/i18n/locale';

/** A column of the review grid: one target field of the entity shown. */
export interface ReviewColumn {
  field: string;
  /** The mapping target this column comes from, for its label and value labels. */
  target: ImportTargetField | null;
}

/** The import note's field (#57): every source maps it, so it is shown only with text. */
export const NOTE_FIELD = 'import_note';

/** Fields the server stores under other names than the mapping target (#53, #54). */
const STORED_AS: Partial<Record<ImportEntity, Record<string, readonly string[]>>> = {
  contact: { full_name: ['first_name', 'last_name'] },
};

function mappedFields(source: ImportSource, entity: ImportEntity): string[] {
  const mapping = source.column_mapping;
  if (typeof mapping !== 'object' || mapping === null) return [];
  const columns = (mapping as { columns?: unknown }).columns;
  if (typeof columns !== 'object' || columns === null) return [];
  const fields: string[] = [];
  for (const target of Object.values(columns as Record<string, unknown>)) {
    if (typeof target !== 'object' || target === null) continue;
    const { entity: e, field } = target as { entity?: unknown; field?: unknown };
    if (e === entity && typeof field === 'string' && field !== NOTE_FIELD) fields.push(field);
  }
  return fields;
}

function targetsOf(targetsByShape: TargetsByShape, entity: ImportEntity): ImportTargetField[] {
  for (const targets of Object.values(targetsByShape)) {
    const found = targets?.entities.find((item) => item.entity === entity);
    if (found) return found.fields;
  }
  return [];
}

/**
 * The grid's columns for one entity: every field a source maps for it, in the order of
 * the mapping targets (#57). A contact's "Fullständigt namn" is stored split, so it shows
 * as "Förnamn" and "Efternamn".
 */
export function reviewColumns(
  sources: readonly ImportSource[],
  entity: ImportEntity,
  targetsByShape: TargetsByShape,
): ReviewColumn[] {
  const mapped = new Set<string>();
  for (const source of sources) {
    for (const field of mappedFields(source, entity)) {
      for (const stored of STORED_AS[entity]?.[field] ?? [field]) mapped.add(stored);
    }
  }
  const targets = targetsOf(targetsByShape, entity);
  const ordered: ReviewColumn[] = [];
  for (const target of targets) {
    if (mapped.delete(target.field)) ordered.push({ field: target.field, target });
  }
  // Fields without a target here (custom fields since removed, a split name, …) go last.
  for (const field of mapped) ordered.push({ field, target: null });
  return ordered;
}

function formatAmount(minor: number, currency: string): string {
  const amount = new Intl.NumberFormat(intlLocale(), {
    minimumFractionDigits: minor % 100 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  }).format(minor / 100);
  return `${amount} ${currency}`;
}

/**
 * What a cell shows: the text as typed when the value was invalid (the server keeps it
 * only in its issue), otherwise the normalized value with ids shown as names.
 */
export function cellText(
  row: StagedRow,
  column: ReviewColumn,
  members: ImportTargets['members'],
): string {
  const typed = row.issues.find((issue) => issue.field === column.field && issue.input != null);
  if (typed?.input != null) return typed.input;
  if (row.entity_type === 'deal' && column.field === 'amount') {
    const minor = row.values.amount_minor;
    const currency = row.values.currency;
    if (typeof minor === 'number') return formatAmount(minor, String(currency ?? 'SEK'));
  }
  const value = row.values[column.field];
  if (value === null || value === undefined) return '';
  if (column.target?.type === 'owner') {
    return members.find((member) => member.user_id === value)?.name ?? String(value);
  }
  if (column.target?.type === 'select') {
    return column.target.options?.find((option) => option.value === value)?.label ?? String(value);
  }
  return String(value);
}

/**
 * Whether a cell can be edited as text. "Ansvarig" and select fields hold ids chosen in
 * step 2 (#57), so typing a name there would store text where an id belongs.
 */
export function isTextColumn(column: ReviewColumn): boolean {
  return column.target?.type !== 'owner' && column.target?.type !== 'select';
}
