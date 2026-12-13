import {
  type Announcements,
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type DragStartEvent,
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import { sortableKeyboardCoordinates } from '@dnd-kit/sortable';
import { useQueryClient } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type Deal, moveDeal, usePipelines, useRefreshDeals } from '@/api/deals';
import { type Board, boardKey, fetchColumnPage, useDealsBoard } from '@/api/dealsBoard';
import type { BoardProps } from '@/components/record-table/RecordTable';
import { useToast } from '@/components/toast/Toast';
import { LostReasonDialog } from '@/features/deals/LostReasonDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import { dropCollision } from './collision';
import { DealCardBody } from './DealCard';
import { COLUMN_PREFIX, KanbanColumn } from './KanbanColumn';
import { applyMove, neighbours, type Target } from './moveLogic';
import './kanban.css';

/** A long press lifts a card on a touch screen (#132); a shorter touch scrolls the board. */
const TOUCH_DELAY_MS = 250;
const TOUCH_TOLERANCE_PX = 5;

/**
 * The deals kanban (#45): one column per stage of the chosen pipeline. Writers drag cards
 * (mouse, keyboard, or a long press on a touch screen, #132) or use the card menu
 * `Flytta till steg`; Läsare only look. A move is optimistic and rolled back on error.
 */
export function KanbanBoard(props: BoardProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const toast = useToast();
  const refreshDeals = useRefreshDeals();
  const canWrite = usePermission('records.write');
  const narrow = useMediaQuery(MOBILE_QUERY);
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const draggable = canWrite;
  const pipelines = usePipelines();
  const pipelineSelectId = useId();
  const query = {
    pipelineId: props.pipelineId,
    search: props.search,
    filters: props.filters,
    showClosed: props.showClosed,
  };
  const key = boardKey(organization.slug, query);
  const board = useDealsBoard(query);
  const [active, setActive] = useState<Deal | null>(null);
  const [pendingLost, setPendingLost] = useState<{ deal: Deal; target: Target } | null>(null);
  const [loadingMore, setLoadingMore] = useState<string | null>(null);
  const today = formatDate(new Date());

  // Mouse and touch apart: a mouse drags after 6 px, a finger only after a long press, so
  // a swipe still scrolls the columns.
  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, {
      activationConstraint: { delay: TOUCH_DELAY_MS, tolerance: TOUCH_TOLERANCE_PX },
    }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const data = board.data;
  const columns = useMemo(() => data?.columns ?? [], [data]);
  const cardsById = useMemo(
    () => new Map(columns.flatMap((c) => c.cards.map((card) => [card.id, card] as const))),
    [columns],
  );
  const stageName = (id: string | undefined) =>
    columns.find((c) => c.stage.id === id)?.stage.name ?? '';

  /** The column and index a drop on `overId` (a card or a column) means. */
  function targetOf(overId: string, dealId: string): Target | null {
    if (overId.startsWith(COLUMN_PREFIX)) {
      const stageId = overId.slice(COLUMN_PREFIX.length);
      const column = columns.find((c) => c.stage.id === stageId);
      if (!column) return null;
      return { stageId, index: column.cards.filter((c) => c.id !== dealId).length };
    }
    const column = columns.find((c) => c.cards.some((card) => card.id === overId));
    if (!column) return null;
    return { stageId: column.stage.id, index: column.cards.findIndex((c) => c.id === overId) };
  }

  async function perform(deal: Deal, target: Target, lostReason?: string | null) {
    const snapshot = queryClient.getQueryData<Board>(key);
    const column = columns.find((c) => c.stage.id === target.stageId);
    const extra = {
      ...neighbours(column?.cards ?? [], deal.id, target.index),
      ...(lostReason !== undefined ? { lost_reason: lostReason } : {}),
    };
    if (snapshot) queryClient.setQueryData<Board>(key, applyMove(snapshot, deal, target));
    try {
      await moveDeal(organization.slug, deal, target.stageId, extra);
    } catch (caught) {
      if (snapshot) queryClient.setQueryData<Board>(key, snapshot);
      toast({
        message:
          caught instanceof ApiError && caught.status === 409
            ? t('kanban.conflict')
            : caught instanceof ApiError
              ? errorMessage(caught)
              : t('errors.generic'),
      });
    } finally {
      await refreshDeals();
    }
  }

  function move(deal: Deal, target: Target) {
    const column = columns.find((c) => c.stage.id === target.stageId);
    if (!column) return;
    const sameStage = deal.stage_id === target.stageId;
    if (sameStage) {
      const from = column.cards.findIndex((c) => c.id === deal.id);
      if (from === target.index) return;
    }
    // Into a lost stage: "Varför förlorades affären?" first; Avbryt cancels the move.
    if (column.stage.category === 'lost' && !sameStage) {
      setPendingLost({ deal, target });
      return;
    }
    void perform(deal, target);
  }

  function onDragStart(event: DragStartEvent) {
    setActive(cardsById.get(String(event.active.id)) ?? null);
  }

  function onDragEnd(event: DragEndEvent) {
    setActive(null);
    const deal = cardsById.get(String(event.active.id));
    if (!deal || !event.over) return;
    const target = targetOf(String(event.over.id), deal.id);
    if (target) move(deal, target);
  }

  function moveTo(dealId: string, stageId: string) {
    const deal = cardsById.get(dealId);
    const column = columns.find((c) => c.stage.id === stageId);
    if (!deal || !column) return;
    move(deal, { stageId, index: column.cards.filter((c) => c.id !== dealId).length });
  }

  async function showMore(stageId: string, cursor: string) {
    setLoadingMore(stageId);
    try {
      const page = await fetchColumnPage(organization.slug, stageId, cursor, props);
      queryClient.setQueryData<Board>(key, (current) =>
        current
          ? {
              ...current,
              columns: current.columns.map((c) =>
                c.stage.id === stageId
                  ? { ...c, cards: [...c.cards, ...page.cards], next_cursor: page.next_cursor }
                  : c,
              ),
            }
          : current,
      );
    } catch {
      toast({ message: t('errors.generic') });
    } finally {
      setLoadingMore(null);
    }
  }

  const announcements: Announcements = {
    onDragStart: ({ active: a }) =>
      t('kanban.a11y.picked', { name: cardsById.get(String(a.id))?.name ?? '' }),
    onDragOver: ({ active: a, over }) => {
      const name = cardsById.get(String(a.id))?.name ?? '';
      if (!over) return t('kanban.a11y.outside', { name });
      const target = targetOf(String(over.id), String(a.id));
      return t('kanban.a11y.over', { name, stage: stageName(target?.stageId) });
    },
    onDragEnd: ({ active: a, over }) => {
      const name = cardsById.get(String(a.id))?.name ?? '';
      if (!over) return t('kanban.a11y.cancelled', { name });
      const target = targetOf(String(over.id), String(a.id));
      return t('kanban.a11y.dropped', { name, stage: stageName(target?.stageId) });
    },
    onDragCancel: ({ active: a }) =>
      t('kanban.a11y.cancelled', { name: cardsById.get(String(a.id))?.name ?? '' }),
  };

  if (board.isPending) return <p>{t('common.loading')}</p>;
  if (board.isError || !data) return <p role="alert">{t('errors.generic')}</p>;
  if (!data.pipeline) return <p className="record-table__empty">{t('kanban.noPipeline')}</p>;

  const pipeline = data.pipeline;
  const card = {
    pipelineKind: pipeline.kind,
    today,
    moveTargets: canWrite ? columns.map((c) => c.stage) : undefined,
    // A phone shows "Flytta till…" as text: long press is not discoverable (#132).
    labelledMenu: narrow,
  };

  return (
    <div className="kanban">
      <div className="kanban__controls">
        {(pipelines.data?.length ?? 0) > 1 && (
          <label className="kanban__pipeline" htmlFor={pipelineSelectId}>
            <span>{t('kanban.pipeline')}</span>
            <select
              id={pipelineSelectId}
              value={pipeline.id}
              onChange={(event) => props.onPipelineChange(event.target.value)}
            >
              {pipelines.data?.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="kanban__closed">
          <input
            type="checkbox"
            checked={props.showClosed}
            onChange={(event) => props.onShowClosedChange(event.target.checked)}
          />
          {t('kanban.showClosed')}
        </label>
        {props.showClosed && (
          <span className="kanban__note">{t('kanban.closedNote', { days: data.closed_days })}</span>
        )}
      </div>
      <DndContext
        sensors={sensors}
        collisionDetection={dropCollision}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
        onDragCancel={() => setActive(null)}
        accessibility={{
          announcements,
          screenReaderInstructions: { draggable: t('kanban.a11y.instructions') },
        }}
      >
        <div className="kanban__columns">
          {columns.map((column) => (
            <KanbanColumn
              key={column.stage.id}
              column={column}
              currency={pipeline.currency}
              collapsed={column.stage.category !== 'open' && !props.showClosed}
              draggable={draggable}
              card={card}
              onMoveTo={moveTo}
              loadingMore={loadingMore === column.stage.id}
              onShowMore={() =>
                column.next_cursor && void showMore(column.stage.id, column.next_cursor)
              }
            />
          ))}
        </div>
        <DragOverlay dropAnimation={reducedMotion ? null : undefined}>
          {active && (
            <div className="kanban-card kanban-card--overlay">
              <DealCardBody deal={active} pipelineKind={pipeline.kind} today={today} />
            </div>
          )}
        </DragOverlay>
      </DndContext>
      {pendingLost && (
        <LostReasonDialog
          onCancel={() => setPendingLost(null)}
          onSave={(reason) => {
            const { deal, target } = pendingLost;
            setPendingLost(null);
            void perform(deal, target, reason);
          }}
        />
      )}
    </div>
  );
}
