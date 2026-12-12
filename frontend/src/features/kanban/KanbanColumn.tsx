import { useDroppable } from '@dnd-kit/core';
import { SortableContext, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { useTranslation } from 'react-i18next';

import type { BoardColumn } from '@/api/dealsBoard';
import { formatAmount } from '@/lib/money';

import { type CardProps, SortableDealCard, StaticDealCard } from './DealCard';

export const COLUMN_PREFIX = 'column:';

interface KanbanColumnProps {
  column: BoardColumn;
  currency: string;
  /** Won and lost columns without `Visa stängda`: header only, still a drop target. */
  collapsed: boolean;
  draggable: boolean;
  card: Omit<CardProps, 'deal'>;
  onMoveTo: (dealId: string, stageId: string) => void;
  loadingMore: boolean;
  onShowMore: () => void;
}

export function KanbanColumn({
  column,
  currency,
  collapsed,
  draggable,
  card,
  onMoveTo,
  loadingMore,
  onShowMore,
}: KanbanColumnProps) {
  const { t } = useTranslation();
  const { setNodeRef, isOver } = useDroppable({ id: `${COLUMN_PREFIX}${column.stage.id}` });
  const sum = formatAmount(column.annualized_minor, currency);
  const titleId = `kanban-column-${column.stage.id}`;

  return (
    <section
      ref={setNodeRef}
      className={`kanban-column${collapsed ? ' kanban-column--collapsed' : ''}${
        isOver ? ' kanban-column--over' : ''
      }`}
      aria-labelledby={titleId}
      data-stage={column.stage.key}
    >
      <header className="kanban-column__header">
        <h2 id={titleId} className="kanban-column__title">
          {column.stage.name}
          <span className="kanban-column__count">{column.count}</span>
        </h2>
        <p className="kanban-column__sum">
          {t('kanban.annualValue', { amount: sum })}
          {column.other_currency > 0 && <span aria-hidden="true"> *</span>}
        </p>
        {column.other_currency > 0 && (
          // Visible, not a tooltip: touch and screen reader users get it too.
          <p className="kanban-column__note">
            <span aria-hidden="true">* </span>
            {t('kanban.otherCurrency', { count: column.other_currency, currency })}
          </p>
        )}
      </header>
      {!collapsed && (
        <SortableContext
          items={column.cards.map((c) => c.id)}
          strategy={verticalListSortingStrategy}
        >
          <ul className="kanban-column__cards">
            {column.cards.map((deal) =>
              draggable ? (
                <SortableDealCard
                  key={deal.id}
                  deal={deal}
                  {...card}
                  onMoveTo={(stageId) => onMoveTo(deal.id, stageId)}
                />
              ) : (
                <StaticDealCard
                  key={deal.id}
                  deal={deal}
                  {...card}
                  onMoveTo={(stageId) => onMoveTo(deal.id, stageId)}
                />
              ),
            )}
          </ul>
          {column.next_cursor && (
            <button
              type="button"
              className="button kanban-column__more"
              disabled={loadingMore}
              onClick={onShowMore}
            >
              {t('recordTable.showMore')}
            </button>
          )}
        </SortableContext>
      )}
    </section>
  );
}
