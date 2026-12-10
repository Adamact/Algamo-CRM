import { Download } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { ImportCounts, StagedRowFilter } from '@/api/imports';
import { formatCount } from '@/lib/format';

/** The filter chips of "Granska"; "Nya", "Uppdateras" and "Hoppas över" once analysed (#59). */
export type ReviewFilter = 'all' | 'error' | 'warning' | 'excluded' | 'create' | 'update' | 'skip';

export const FILTER_QUERY: Record<ReviewFilter, Pick<StagedRowFilter, 'status' | 'action'>> = {
  all: {},
  error: { status: 'error' },
  warning: { status: 'warning' },
  excluded: { status: 'excluded' },
  create: { action: 'create' },
  update: { action: 'update' },
  skip: { action: 'skip' },
};

const FILTER_LABELS = {
  all: 'imports.review.filters.all',
  error: 'imports.review.filters.error',
  warning: 'imports.review.filters.warning',
  excluded: 'imports.review.filters.excluded',
  create: 'imports.review.filters.create',
  update: 'imports.review.filters.update',
  skip: 'imports.review.filters.skip',
} as const satisfies Record<ReviewFilter, string>;

const FILTERS: readonly ReviewFilter[] = ['all', 'error', 'warning', 'excluded'];
const PLAN_FILTERS: readonly ReviewFilter[] = ['create', 'update', 'skip'];

/** Rows that would be imported: neither errors nor excluded. */
export function committableRows(counts: ImportCounts | undefined): number {
  const by = counts?.by_status ?? {};
  return (by.valid ?? 0) + (by.warning ?? 0);
}

interface ReviewToolbarProps {
  counts: ImportCounts | undefined;
  /** The batch has a current plan: show its filter chips. */
  planned?: boolean;
  filter: ReviewFilter;
  onFilterChange: (filter: ReviewFilter) => void;
  readOnly: boolean;
  busy: boolean;
  onExcludeErrors: () => void;
  onClearInvalid: () => void;
  onDownloadReport: () => void;
}

/** Counters, filter chips and the bulk actions above the grid (#58). */
export function ReviewToolbar({
  counts,
  planned = false,
  filter,
  onFilterChange,
  readOnly,
  busy,
  onExcludeErrors,
  onClearInvalid,
  onDownloadReport,
}: ReviewToolbarProps) {
  const { t } = useTranslation();
  const by = counts?.by_status ?? {};
  const errors = by.error ?? 0;
  const warnings = by.warning ?? 0;
  const excluded = by.excluded ?? 0;
  const total = counts?.rows ?? 0;
  const parts = [
    t('imports.review.counts.rows', { count: total, formatted: formatCount(total) }),
    t('imports.review.counts.ok', { formatted: formatCount(by.valid ?? 0) }),
    t('imports.review.counts.warnings', { count: warnings, formatted: formatCount(warnings) }),
    t('imports.review.counts.errors', { count: errors, formatted: formatCount(errors) }),
  ];
  if (excluded > 0) {
    parts.push(t('imports.review.counts.excluded', { formatted: formatCount(excluded) }));
  }

  return (
    <div className="import-review__toolbar">
      <p className="import-review__counts" role="status">
        {parts.join(' · ')}
      </p>
      <div className="import-review__toolbar-row">
        <div
          role="group"
          aria-label={t('imports.review.filters.label')}
          className="import-review__chips"
        >
          {(planned ? [...FILTERS, ...PLAN_FILTERS] : FILTERS).map((item) => (
            <button
              key={item}
              type="button"
              className="import-review__chip"
              aria-pressed={filter === item}
              onClick={() => onFilterChange(item)}
            >
              {t(FILTER_LABELS[item])}
            </button>
          ))}
        </div>
        <div className="import-review__bulk">
          {!readOnly && (
            <>
              <button
                type="button"
                className="button button--small"
                disabled={busy || errors === 0}
                onClick={onExcludeErrors}
              >
                {t('imports.review.excludeErrors')}
              </button>
              <button
                type="button"
                className="button button--small"
                disabled={busy || errors === 0}
                onClick={onClearInvalid}
              >
                {t('imports.review.clearInvalid')}
              </button>
            </>
          )}
          <button
            type="button"
            className="button button--small"
            disabled={busy || errors + warnings === 0}
            onClick={onDownloadReport}
          >
            <Download aria-hidden="true" size={14} /> {t('imports.review.downloadReport')}
          </button>
        </div>
      </div>
    </div>
  );
}
