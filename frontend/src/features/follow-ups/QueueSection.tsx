import { type ReactNode, useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import type { QueueRow as QueueRowData } from '@/api/followUps';

import { shortDay } from './useFollowUpMutations';

interface QueueSectionProps {
  /** The section's heading, e.g. "Försenade". */
  label: string;
  count: number;
  rows: QueueRowData[];
  renderRow: (row: QueueRowData) => ReactNode;
  /** Försenade: the red accent. */
  accent?: 'danger';
  /** Kommande: collapsible (collapsed by default), rows grouped by day. */
  collapsible?: boolean;
  expanded?: boolean;
  onToggleExpanded?: () => void;
  groupByDay?: boolean;
  /** Null hides "Markera alla i sektionen" (members who cannot change follow-ups). */
  selectedIds: ReadonlySet<string> | null;
  onSelectAll: (ids: string[], selected: boolean) => void;
  /** Below the rows ("Visa fler") or above them (Överlämna ansvar). */
  footer?: ReactNode;
  header?: ReactNode;
}

/** A section of Följ upp idag (#90) with its count, "Markera alla i sektionen" and rows. */
export function QueueSection({
  label,
  count,
  rows,
  renderRow,
  accent,
  collapsible = false,
  expanded = true,
  onToggleExpanded,
  groupByDay = false,
  selectedIds,
  onSelectAll,
  footer,
  header,
}: QueueSectionProps) {
  const { t } = useTranslation();
  const headingId = useId();
  const listId = useId();
  const selectAllRef = useRef<HTMLInputElement>(null);
  const ids = rows.map((row) => row.follow_up.id);
  const chosen = selectedIds ? ids.filter((id) => selectedIds.has(id)).length : 0;
  const all = ids.length > 0 && chosen === ids.length;
  const some = chosen > 0 && !all;

  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = some;
  }, [some]);

  const title = (
    <>
      {label} <span className="queue-section__count">{count}</span>
    </>
  );

  const groups: [string, QueueRowData[]][] = [];
  if (groupByDay) {
    for (const row of rows) {
      const last = groups.at(-1);
      if (last && last[0] === row.follow_up.due_date) last[1].push(row);
      else groups.push([row.follow_up.due_date, [row]]);
    }
  }

  const classes = ['queue-section'];
  if (accent === 'danger') classes.push('queue-section--danger');
  return (
    <section className={classes.join(' ')} aria-labelledby={headingId}>
      <div className="queue-section__header">
        <h2 id={headingId} className="queue-section__title">
          {collapsible ? (
            <button
              type="button"
              className="queue-section__toggle"
              aria-expanded={expanded}
              aria-controls={listId}
              onClick={onToggleExpanded}
            >
              <span
                className={
                  expanded
                    ? 'queue-section__chevron queue-section__chevron--open'
                    : 'queue-section__chevron'
                }
                aria-hidden="true"
              />{' '}
              {title}
            </button>
          ) : (
            title
          )}
        </h2>
        {selectedIds && expanded && ids.length > 0 && (
          <label className="queue-section__select-all">
            <input
              ref={selectAllRef}
              type="checkbox"
              checked={all}
              aria-label={t('followUps.queue.selectAllIn', { section: label })}
              onChange={() => onSelectAll(ids, !all)}
            />{' '}
            <span aria-hidden="true">{t('followUps.queue.selectAll')}</span>
          </label>
        )}
      </div>
      {header}
      <div id={listId} hidden={!expanded}>
        {expanded &&
          (groupByDay ? (
            groups.map(([day, dayRows]) => (
              <div key={day} className="queue-section__day">
                <h3 className="queue-section__day-title">{shortDay(day)}</h3>
                <ul className="queue-section__list">{dayRows.map(renderRow)}</ul>
              </div>
            ))
          ) : (
            <ul className="queue-section__list">{rows.map(renderRow)}</ul>
          ))}
        {expanded && footer}
      </div>
    </section>
  );
}
