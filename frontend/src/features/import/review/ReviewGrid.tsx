import { Ban, CircleAlert, CircleCheck, TriangleAlert } from 'lucide-react';
import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { ImportTargets, StagedRow } from '@/api/imports';

import { cellText, isTextColumn, type ReviewColumn } from './columns';
import { issueMessage, type RowPlace } from './issueLabels';
import { IssueCell } from './IssueCell';

/** Every body row is this tall (import.css keeps it so): the window is computed from it. */
export const ROW_HEIGHT = 40;
/** Rows rendered above and below the visible ones. */
const OVERSCAN = 8;
/** When the visible end is this close to the last loaded row, load the next page. */
const PREFETCH_ROWS = 60;
/** jsdom and the first render have no layout: assume a grid this tall. */
const FALLBACK_HEIGHT = 480;

export interface LabeledColumn extends ReviewColumn {
  label: string;
}

interface ReviewGridProps {
  caption: string;
  rows: readonly StagedRow[];
  columns: readonly LabeledColumn[];
  members: ImportTargets['members'];
  /** "kunder.xlsx › Blad1": only when the batch has several sources. */
  sourceLabel: ((row: StagedRow) => string) | null;
  readOnly: boolean;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => unknown;
  onSave: (row: StagedRow, field: string, text: string) => Promise<unknown>;
  onToggleExcluded: (row: StagedRow) => void;
  /** The row's file and sheet, so a message about a row of the same file says "rad 12". */
  place?: (row: StagedRow) => RowPlace | undefined;
  /** The "Åtgärd" column (#59), once the batch is analysed: `render` returns its cell. */
  plan?: { label: string; render: (row: StagedRow) => ReactNode } | null;
}

function useViewportHeight(element: React.RefObject<HTMLElement | null>): number {
  const [height, setHeight] = useState(FALLBACK_HEIGHT);
  useLayoutEffect(() => {
    const node = element.current;
    if (!node) return;
    const measure = () => setHeight(node.clientHeight || FALLBACK_HEIGHT);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [element]);
  return height;
}

function StatusCell({ row, here }: { row: StagedRow; here: RowPlace | undefined }) {
  const { t } = useTranslation();
  const rowIssues = row.issues.filter((issue) => issue.field === '');
  const rowMessages = rowIssues.map((issue) => issueMessage(issue, t, here)).join(' ');
  let icon;
  let label;
  if (row.status === 'excluded') {
    icon = <Ban aria-hidden="true" size={16} />;
    label = t('imports.review.status.excluded');
  } else if (row.status === 'error') {
    icon = <CircleAlert aria-hidden="true" size={16} />;
    label = t('imports.review.status.error');
  } else if (row.status === 'warning') {
    icon = <TriangleAlert aria-hidden="true" size={16} />;
    label = t('imports.review.status.warning');
  } else {
    icon = <CircleCheck aria-hidden="true" size={16} />;
    label = t('imports.review.status.ok');
  }
  return (
    <td
      className={`import-review__status import-review__status--${row.status}`}
      title={rowMessages ? `${label}: ${rowMessages}` : label}
    >
      {icon}
      <span className="visually-hidden">
        {label}
        {rowMessages && `: ${rowMessages}`}
      </span>
    </td>
  );
}

/**
 * The staged rows of "Granska" (#58), virtualized: only the rows in view (and a few
 * around them) are in the DOM, and the next keyset page loads as the end comes near.
 */
export function ReviewGrid({
  caption,
  rows,
  columns,
  members,
  sourceLabel,
  readOnly,
  hasNextPage,
  isFetchingNextPage,
  fetchNextPage,
  onSave,
  onToggleExcluded,
  place,
  plan = null,
}: ReviewGridProps) {
  const { t } = useTranslation();
  const scroller = useRef<HTMLDivElement>(null);
  const viewport = useViewportHeight(scroller);
  const [scrollTop, setScrollTop] = useState(0);

  const first = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const visibleEnd = Math.ceil((scrollTop + viewport) / ROW_HEIGHT);
  const last = Math.min(rows.length, visibleEnd + OVERSCAN);
  const shown = rows.slice(first, last);

  useEffect(() => {
    if (hasNextPage && !isFetchingNextPage && visibleEnd >= rows.length - PREFETCH_ROWS) {
      void fetchNextPage();
    }
  }, [hasNextPage, isFetchingNextPage, visibleEnd, rows.length, fetchNextPage]);

  // Status, Rad, (Källa), the fields and the row action.
  const columnCount =
    2 + (sourceLabel ? 1 : 0) + columns.length + (plan ? 1 : 0) + (readOnly ? 0 : 1);
  const before = first * ROW_HEIGHT;
  const after = (rows.length - last) * ROW_HEIGHT;

  return (
    <div
      ref={scroller}
      className="import-review__scroller"
      // Keyboard users scroll the grid itself (it is the only scrolling region of the step).
      tabIndex={0}
      role="region"
      aria-label={caption}
      onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
    >
      <table className="import-review__table" aria-rowcount={hasNextPage ? -1 : rows.length + 1}>
        <caption className="visually-hidden">{caption}</caption>
        <thead>
          <tr aria-rowindex={1}>
            <th scope="col" className="import-review__status-head">
              <span className="visually-hidden">{t('imports.review.columns.status')}</span>
            </th>
            <th scope="col">{t('imports.review.columns.row')}</th>
            {sourceLabel && <th scope="col">{t('imports.review.columns.source')}</th>}
            {columns.map((column) => (
              <th key={column.field} scope="col">
                {column.label}
              </th>
            ))}
            {plan && <th scope="col">{plan.label}</th>}
            {!readOnly && (
              <th scope="col">
                <span className="visually-hidden">{t('imports.review.columns.actions')}</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {before > 0 && (
            <tr aria-hidden="true" className="import-review__spacer" style={{ height: before }}>
              <td colSpan={columnCount} />
            </tr>
          )}
          {shown.map((row, offset) => {
            const index = first + offset;
            const excluded = row.status === 'excluded';
            return (
              <tr
                key={row.id}
                aria-rowindex={index + 2}
                className={excluded ? 'import-review__row--excluded' : undefined}
              >
                <StatusCell row={row} here={place?.(row)} />
                <td className="import-review__number">{row.source_row_number}</td>
                {sourceLabel && <td className="import-review__source">{sourceLabel(row)}</td>}
                {columns.map((column) => (
                  <IssueCell
                    key={column.field}
                    text={cellText(row, column, members)}
                    issues={row.issues.filter((issue) => issue.field === column.field)}
                    columnLabel={column.label}
                    rowNumber={row.source_row_number}
                    here={place?.(row)}
                    editable={!readOnly && !excluded && isTextColumn(column)}
                    onSave={(text) => onSave(row, column.field, text)}
                  />
                ))}
                {plan?.render(row)}
                {!readOnly && (
                  <td className="import-review__action">
                    <button
                      type="button"
                      className="button button--small"
                      aria-label={t(
                        excluded ? 'imports.review.includeRow' : 'imports.review.excludeRow',
                        { row: row.source_row_number },
                      )}
                      onClick={() => onToggleExcluded(row)}
                    >
                      {t(excluded ? 'imports.review.include' : 'imports.review.exclude')}
                    </button>
                  </td>
                )}
              </tr>
            );
          })}
          {after > 0 && (
            <tr aria-hidden="true" className="import-review__spacer" style={{ height: after }}>
              <td colSpan={columnCount} />
            </tr>
          )}
          {isFetchingNextPage && (
            <tr>
              <td colSpan={columnCount} className="import-review__loading" role="status">
                {t('imports.review.loadingMore')}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
