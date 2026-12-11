import type { TFunction } from 'i18next';

import type { EntityCounts, ImportBatch, ImportEntity, ImportPerson } from '@/api/imports';
import { isPaused } from '@/features/import/commit/CommitStep';
import { formatCount } from '@/lib/format';

type Translate = TFunction;

/** The statuses "Importhistorik" shows (#61): the batch's own, plus derived ones. */
export type HistoryStatus =
  | 'draft'
  | 'committing'
  | 'paused'
  | 'committed'
  | 'partial'
  | 'locked'
  | 'failed'
  | 'undoing'
  | 'undone'
  | 'cancelled'
  | 'expired';

export const STATUS_LABELS = {
  draft: 'imports.history.status.draft',
  committing: 'imports.history.status.committing',
  paused: 'imports.history.status.paused',
  committed: 'imports.history.status.committed',
  partial: 'imports.history.status.partial',
  locked: 'imports.history.status.locked',
  failed: 'imports.history.status.failed',
  undoing: 'imports.history.status.undoing',
  undone: 'imports.history.status.undone',
  cancelled: 'imports.history.status.cancelled',
  expired: 'imports.history.status.expired',
} as const satisfies Record<HistoryStatus, string>;

const UNDOABLE = new Set(['committed', 'partially_committed']);

/** Whether "Ångra import" is still possible: imported, and within the 30 days. */
export function undoOpen(batch: ImportBatch, now: number = Date.now()): boolean {
  return (
    UNDOABLE.has(batch.status) &&
    !!batch.undo_expires_at &&
    new Date(batch.undo_expires_at).getTime() > now
  );
}

/** "Pausad" (no progress for 2 minutes) and "Kan inte längre ångras" (past 30 days). */
export function historyStatus(batch: ImportBatch, now: number = Date.now()): HistoryStatus {
  switch (batch.status) {
    case 'draft':
    case 'planned':
      return 'draft';
    case 'committing':
      return isPaused(batch, now) ? 'paused' : 'committing';
    case 'committed':
    case 'partially_committed':
      if (!undoOpen(batch, now)) return 'locked';
      return batch.status === 'committed' ? 'committed' : 'partial';
    case 'failed':
    case 'undoing':
    case 'undone':
    case 'cancelled':
    case 'expired':
      return batch.status;
    default:
      return 'draft';
  }
}

/** Resume and undo: the importer or an org admin (the server checks again). */
export function mayManage(batch: ImportBatch, userId: string | undefined, isAdmin: boolean) {
  return isAdmin || (userId !== undefined && batch.created_by_user_id === userId);
}

/** "Anna Ek", "Anna Ek (Tidigare medlem)". */
export function personName(person: ImportPerson | null | undefined, t: Translate): string {
  if (!person) return t('imports.history.formerUnknown');
  const name = person.name ?? t('imports.history.unnamed');
  return person.former ? t('imports.history.former', { name }) : name;
}

/** "kunder_2024.xlsx › Blad1, kontakter.csv". */
export function filesText(batch: ImportBatch, t: Translate): string {
  return (batch.files ?? [])
    .map((file) =>
      file.sheet_name
        ? t('imports.map.tabLabel', { file: file.file_name, sheet: file.sheet_name })
        : file.file_name,
    )
    .join(', ');
}

/** "120 nya · 34 uppdaterade · 8 fel", or "" before the import ran. */
export function resultSummary(batch: ImportBatch, t: Translate): string {
  const result = batch.counts?.result;
  if (!result) return '';
  let created = 0;
  let updated = 0;
  for (const actions of Object.values(result.committed)) {
    created += actions?.create ?? 0;
    updated += (actions?.update ?? 0) + (actions?.restore_and_update ?? 0);
  }
  const failed = result.failed + result.not_imported;
  const parts = [
    t('imports.history.result.created', { formatted: formatCount(created) }),
    t('imports.history.result.updated', { formatted: formatCount(updated) }),
  ];
  if (failed > 0)
    parts.push(t('imports.history.result.failed', { formatted: formatCount(failed) }));
  return parts.join(' · ');
}

const ENTITIES: readonly ImportEntity[] = ['company', 'contact', 'deal'];

const COUNT_KEYS = {
  company: 'imports.history.count.company',
  contact: 'imports.history.count.contact',
  deal: 'imports.history.count.deal',
} as const satisfies Record<ImportEntity, string>;

/** "120 kunder och 210 kontaktpersoner", or "" when nothing is counted. */
export function entityList(counts: EntityCounts | undefined, t: Translate): string {
  const parts = ENTITIES.filter((entity) => (counts?.[entity] ?? 0) > 0).map((entity) => {
    const count = counts?.[entity] ?? 0;
    return t(COUNT_KEYS[entity], { count, formatted: formatCount(count) });
  });
  return new Intl.ListFormat('sv', { style: 'long', type: 'conjunction' }).format(parts);
}

export const ROW_STATUS_LABELS = {
  committed: 'imports.history.rowStatus.committed',
  failed: 'imports.history.rowStatus.failed',
  skipped: 'imports.history.rowStatus.skipped',
  excluded: 'imports.history.rowStatus.excluded',
  error: 'imports.history.rowStatus.error',
  pending: 'imports.history.rowStatus.pending',
  valid: 'imports.history.rowStatus.pending',
  warning: 'imports.history.rowStatus.pending',
} as const;

export const ACTION_LABELS = {
  create: 'imports.history.action.create',
  update: 'imports.history.action.update',
  restore_and_update: 'imports.history.action.restore',
  link_existing: 'imports.history.action.link',
  skip: 'imports.history.action.skip',
} as const;

export const CONFLICT_REASONS = {
  changed: 'imports.history.undo.reason.changed',
  related: 'imports.history.undo.reason.related',
  merged: 'imports.history.undo.reason.merged',
} as const;

/** Why the undo keeps a record: "ändrad efter importen", … */
export function conflictReason(reason: string | undefined, t: Translate): string {
  return reason && reason in CONFLICT_REASONS
    ? t(CONFLICT_REASONS[reason as keyof typeof CONFLICT_REASONS])
    : t('imports.history.undo.reason.other');
}
