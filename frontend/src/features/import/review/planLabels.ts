import type { TFunction } from 'i18next';

import type { ImportEntity, ImportPlanSummary, StagedRow } from '@/api/imports';
import { orgPath } from '@/org/useOrg';

import { placeText, type RowPlace } from './issueLabels';

type Translate = TFunction;

/** How the "Åtgärd" chip looks: its text and its tone. */
export interface PlanChip {
  text: string;
  tone: 'create' | 'update' | 'restore' | 'skip' | 'stub' | 'blocked' | 'pending';
  /** The existing record an update targets, for the link. */
  record: { id: string; name: string } | null;
}

/**
 * "Ny", "Uppdaterar: Exempel Grossisten AB", "Återställs från papperskorgen", "Hoppas över
 * (dubblett av rad 12)", "Skapas automatiskt" (#59), from the row's planned action.
 */
export function planChip(row: StagedRow, t: Translate, here?: RowPlace): PlanChip {
  const record = row.match_record ?? null;
  const link = record ? { id: record.id, name: record.name } : null;
  if (row.status === 'excluded')
    return { text: t('imports.review.status.excluded'), tone: 'skip', record: null };
  if (row.match_reason === 'stub') {
    return { text: t('imports.review.action.stub'), tone: 'stub', record: null };
  }
  switch (row.planned_action) {
    case 'create':
      return { text: t('imports.review.action.create'), tone: 'create', record: null };
    case 'update':
    case 'link_existing':
      return record
        ? {
            text: t('imports.review.action.update', { name: record.name }),
            tone: 'update',
            record: link,
          }
        : { text: t('imports.review.action.updateExisting'), tone: 'update', record: null };
    case 'restore_and_update':
      return record
        ? {
            text: t('imports.review.action.restore', { name: record.name }),
            tone: 'restore',
            record: link,
          }
        : { text: t('imports.review.action.restoreExisting'), tone: 'restore', record: null };
    case 'skip': {
      if (row.match_reason === 'in_batch') {
        const duplicate = row.issues.find((issue) => issue.code === 'in_batch_duplicate');
        if (duplicate) {
          const place = placeText(duplicate.params, here, t);
          return {
            text: t('imports.review.action.skipDuplicate', { place }),
            tone: 'skip',
            record: null,
          };
        }
      }
      if (row.match_reason === 'deleted') {
        return { text: t('imports.review.action.skipDeleted'), tone: 'skip', record: null };
      }
      return { text: t('imports.review.action.skip'), tone: 'skip', record: null };
    }
    default:
      return row.issues.some(
        (issue) => issue.code === 'ambiguous_match' || issue.code === 'override_record_missing',
      )
        ? { text: t('imports.review.action.blocked'), tone: 'blocked', record: null }
        : { text: t('imports.review.action.pending'), tone: 'pending', record: null };
  }
}

const RECORD_PATHS = {
  company: 'companies',
  contact: 'people',
  deal: 'deals',
} as const satisfies Record<ImportEntity, string>;

/** The record page of the row's existing record. */
export function recordHref(slug: string, entity: ImportEntity, id: string): string {
  return orgPath(slug, `/${RECORD_PATHS[entity]}/${encodeURIComponent(id)}`);
}

/** "12 nya, 3 uppdateras, 1 återställs, 4 hoppas över". */
export function planSummaryText(
  plan: ImportPlanSummary,
  t: Translate,
  format: (n: number) => string,
): string {
  const by = plan.by_action;
  return t('imports.review.plan.summary', {
    create: format(by.create ?? 0),
    update: format((by.update ?? 0) + (by.link_existing ?? 0)),
    restore: format(by.restore_and_update ?? 0),
    skip: format(by.skip ?? 0),
  });
}
