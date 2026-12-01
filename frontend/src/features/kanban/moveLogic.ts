import type { Board } from '@/api/dealsBoard';
import type { Deal } from '@/api/deals';

/** Where a card lands: a stage and its index among that stage's other cards. */
export interface Target {
  stageId: string;
  index: number;
}

/** The neighbour ids the move endpoint (#37) turns into a fractional position. */
export function neighbours(
  cards: Pick<Deal, 'id'>[],
  dealId: string,
  index: number,
): { after_id?: string; before_id?: string } {
  const others = cards.filter((card) => card.id !== dealId);
  const after = others[index - 1];
  const before = others[index];
  return {
    ...(after ? { after_id: after.id } : {}),
    ...(before ? { before_id: before.id } : {}),
  };
}

function sameValue(deal: Deal, currency: string): number {
  return deal.currency === currency ? (deal.annualized_minor ?? 0) : 0;
}

/**
 * The board after moving `deal` to `target` (optimistic update): the card leaves its
 * column and enters the target's at `index`; counts and Årsvärde follow. A card in a
 * collapsed closed column (no cards sent) only changes the counts.
 */
export function applyMove(board: Board, deal: Deal, target: Target): Board {
  const currency = board.pipeline?.currency ?? deal.currency;
  return {
    ...board,
    columns: board.columns.map((column) => {
      let next = column;
      if (column.stage.id === deal.stage_id) {
        next = {
          ...next,
          cards: next.cards.filter((card) => card.id !== deal.id),
          count: Math.max(0, next.count - 1),
          annualized_minor: next.annualized_minor - sameValue(deal, currency),
          other_currency: next.other_currency - (deal.currency === currency ? 0 : 1),
        };
      }
      if (column.stage.id === target.stageId) {
        const cards = next.cards.filter((card) => card.id !== deal.id);
        const moved: Deal = {
          ...deal,
          stage_id: target.stageId,
          stage: {
            ...deal.stage,
            id: target.stageId,
            name: column.stage.name,
            key: column.stage.key,
            category: column.stage.category,
          },
        };
        const closedAndHidden = column.stage.category !== 'open' && !board.show_closed;
        next = {
          ...next,
          cards: closedAndHidden
            ? cards
            : [...cards.slice(0, target.index), moved, ...cards.slice(target.index)],
          count: next.count + 1,
          annualized_minor: next.annualized_minor + sameValue(deal, currency),
          other_currency: next.other_currency + (deal.currency === currency ? 0 : 1),
        };
      }
      return next;
    }),
  };
}

/** Whole days since `iso` (the card's "{n} dagar i steget"). */
export function daysSince(iso: string, now: Date = new Date()): number {
  return Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 86_400_000));
}

/** A passed expected close date on an open deal is shown in red. */
export function isOverdue(deal: Deal, today: string): boolean {
  return (
    deal.stage.category === 'open' &&
    deal.expected_close_date !== null &&
    deal.expected_close_date < today
  );
}
