import { closestCorners, type CollisionDetection, pointerWithin } from '@dnd-kit/core';

import { COLUMN_PREFIX } from './KanbanColumn';

const isColumn = (id: unknown) => String(id).startsWith(COLUMN_PREFIX);

/**
 * Where a dragged card lands (#45).
 *
 * With a pointer (mouse or touch) it is what the pointer is over. A card: that card's
 * place. A column but no card: the nearest card of that column while the pointer is beside
 * or between its cards, and the end of the column below them. The columns are as tall as
 * the board (kanban.css), so the empty space under a short column belongs to that column.
 *
 * `closestCorners` over the whole board compared the dragged card with every card on it:
 * dropped under a short column, the card landed in a taller neighbour, whose cards were
 * nearer than the short column's corners.
 *
 * The keyboard has no pointer and keeps `closestCorners`, and so does a pointer outside
 * every column.
 */
export const dropCollision: CollisionDetection = (args) => {
  const pointer = args.pointerCoordinates;
  const under = pointer ? pointerWithin(args) : [];
  const column = under.find((collision) => isColumn(collision.id));
  if (!pointer || under.length === 0) return closestCorners(args);
  const card = under.find((collision) => !isColumn(collision.id));
  if (card) return [card];
  const lane = column && args.droppableRects.get(column.id);
  if (!column || !lane) return under;

  const cards = args.droppableContainers.filter((container) => {
    const rect = args.droppableRects.get(container.id);
    if (isColumn(container.id) || !rect) return false;
    const middle = rect.left + rect.width / 2;
    return middle >= lane.left && middle <= lane.right;
  });
  const lowest = Math.max(...cards.map((c) => args.droppableRects.get(c.id)?.bottom ?? 0));
  if (cards.length === 0 || pointer.y > lowest) return [column];
  return closestCorners({ ...args, droppableContainers: cards });
};
