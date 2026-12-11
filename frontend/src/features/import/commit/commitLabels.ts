import type { TFunction } from 'i18next';

import type { ImportCounts, ImportEntity, ImportPlanSummary, ImportResult } from '@/api/imports';
import type { ReviewFilter } from '@/features/import/review/ReviewToolbar';
import { formatCount } from '@/lib/format';

/** The actions a summary line counts, in the order they are listed. */
type CountedAction = 'create' | 'update' | 'restore_and_update';

const ENTITIES: readonly ImportEntity[] = ['company', 'contact', 'deal'];
const ACTIONS: readonly CountedAction[] = ['create', 'update', 'restore_and_update'];

/** "120 kunder skapas", "34 kunder uppdateras", … (the dry run, #60). */
const PLAN_KEYS = {
  company: {
    create: 'imports.commit.plan.company.create',
    update: 'imports.commit.plan.company.update',
    restore_and_update: 'imports.commit.plan.company.restore',
  },
  contact: {
    create: 'imports.commit.plan.contact.create',
    update: 'imports.commit.plan.contact.update',
    restore_and_update: 'imports.commit.plan.contact.restore',
  },
  deal: {
    create: 'imports.commit.plan.deal.create',
    update: 'imports.commit.plan.deal.update',
    restore_and_update: 'imports.commit.plan.deal.restore',
  },
} as const satisfies Record<ImportEntity, Record<CountedAction, string>>;

/** "120 kunder skapades", … (the done screen). */
const RESULT_KEYS = {
  company: {
    create: 'imports.commit.result.company.create',
    update: 'imports.commit.result.company.update',
    restore_and_update: 'imports.commit.result.company.restore',
  },
  contact: {
    create: 'imports.commit.result.contact.create',
    update: 'imports.commit.result.contact.update',
    restore_and_update: 'imports.commit.result.contact.restore',
  },
  deal: {
    create: 'imports.commit.result.deal.create',
    update: 'imports.commit.result.deal.update',
    restore_and_update: 'imports.commit.result.deal.restore',
  },
} as const satisfies Record<ImportEntity, Record<CountedAction, string>>;

const REVIEW_FILTER: Record<CountedAction, ReviewFilter> = {
  create: 'create',
  update: 'update',
  restore_and_update: 'update',
};

/** One line of "Det här kommer att hända"; it opens the review grid on those rows. */
export interface SummaryLine {
  key: string;
  text: string;
  entity: ImportEntity | null;
  filter: ReviewFilter;
}

type CountKey =
  | (typeof PLAN_KEYS)[ImportEntity][CountedAction]
  | (typeof RESULT_KEYS)[ImportEntity][CountedAction]
  | 'imports.commit.plan.stubs'
  | 'imports.commit.plan.skip'
  | 'imports.commit.plan.errors'
  | 'imports.commit.result.skipped'
  | 'imports.commit.result.suppressed'
  | 'imports.commit.result.excluded'
  | 'imports.commit.result.notImported';

function counted(t: TFunction, key: CountKey, count: number) {
  return t(key, { count, formatted: formatCount(count) });
}

/**
 * "120 kunder skapas · 3 kunder skapas automatiskt från kontaktlistan · 34 kunder
 * uppdateras · 5 kunder återställs från papperskorgen · 210 kontaktpersoner skapas ·
 * 12 rader hoppas över · 8 rader med fel importeras inte".
 */
export function planLines(
  plan: ImportPlanSummary,
  counts: ImportCounts | undefined,
  t: TFunction,
): SummaryLine[] {
  const lines: SummaryLine[] = [];
  const byEntity = plan.by_entity ?? {};
  for (const entity of ENTITIES) {
    for (const action of ACTIONS) {
      const count = byEntity[entity]?.[action] ?? 0;
      if (count > 0) {
        lines.push({
          key: `${entity}-${action}`,
          text: counted(t, PLAN_KEYS[entity][action], count),
          entity,
          filter: REVIEW_FILTER[action],
        });
      }
      if (entity === 'company' && action === 'create' && plan.stubs > 0) {
        lines.push({
          key: 'stubs',
          text: counted(t, 'imports.commit.plan.stubs', plan.stubs),
          entity: 'company',
          filter: 'create',
        });
      }
    }
  }
  const skipped = plan.by_action.skip ?? 0;
  if (skipped > 0) {
    lines.push({
      key: 'skip',
      text: counted(t, 'imports.commit.plan.skip', skipped),
      entity: null,
      filter: 'skip',
    });
  }
  const errors = (counts?.by_status.error ?? 0) + plan.blocked;
  if (errors > 0) {
    lines.push({
      key: 'errors',
      text: counted(t, 'imports.commit.plan.errors', errors),
      entity: null,
      filter: 'error',
    });
  }
  return lines;
}

/** Whether the import changes existing records ("Jag förstår…" is then required). */
export function plannedUpdates(plan: ImportPlanSummary): number {
  return (plan.by_action.update ?? 0) + (plan.by_action.restore_and_update ?? 0);
}

/** Rows the import will write. */
export function plannedWrites(plan: ImportPlanSummary): number {
  return ACTIONS.reduce((sum, action) => sum + (plan.by_action[action] ?? 0), 0);
}

/** "120 kunder skapades", … from the finished import. */
export function resultLines(result: ImportResult, t: TFunction): string[] {
  const lines: string[] = [];
  for (const entity of ENTITIES) {
    for (const action of ACTIONS) {
      const count = result.committed[entity]?.[action] ?? 0;
      if (count > 0) lines.push(counted(t, RESULT_KEYS[entity][action], count));
    }
  }
  if (result.skipped > 0) lines.push(counted(t, 'imports.commit.result.skipped', result.skipped));
  const suppressed = result.suppressed ?? 0;
  if (suppressed > 0) lines.push(counted(t, 'imports.commit.result.suppressed', suppressed));
  const excluded = result.excluded ?? 0;
  if (excluded > 0) lines.push(counted(t, 'imports.commit.result.excluded', excluded));
  if (result.not_imported > 0) {
    lines.push(counted(t, 'imports.commit.result.notImported', result.not_imported));
  }
  return lines;
}

/** The entities the import wrote, for "Visa importerade kunder" and its siblings. */
export function importedEntities(result: ImportResult): ImportEntity[] {
  return ENTITIES.filter((entity) =>
    Object.values(result.committed[entity] ?? {}).some((count) => (count ?? 0) > 0),
  );
}

/** Why the import skipped a row by itself (#112), or null for a row skipped on purpose. */
export function skipText(code: string | null | undefined, t: TFunction): string | null {
  return code === 'email_suppressed' ? t('imports.commit.skip.suppressed') : null;
}

/** Why a row failed: "Ändrad sedan granskningen", or the generic text. */
export function failureText(code: string | null | undefined, t: TFunction): string {
  return code === 'changed_since_review'
    ? t('imports.commit.failure.changedSinceReview')
    : t('imports.commit.failure.generic');
}
