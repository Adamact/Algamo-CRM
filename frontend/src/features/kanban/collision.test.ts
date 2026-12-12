import type { ClientRect, CollisionDetection, DroppableContainer } from '@dnd-kit/core';
import { describe, expect, it } from 'vitest';

import { dropCollision } from './collision';
import { COLUMN_PREFIX } from './KanbanColumn';

type Args = Parameters<CollisionDetection>[0];

function rect(left: number, top: number, width: number, height: number): ClientRect {
  return { left, top, width, height, right: left + width, bottom: top + height };
}

// Two columns, each as tall as the board (kanban.css): "short" holds one card, "tall" three.
const RECTS: Record<string, ClientRect> = {
  [`${COLUMN_PREFIX}short`]: rect(0, 0, 270, 600),
  [`${COLUMN_PREFIX}tall`]: rect(280, 0, 270, 600),
  s1: rect(10, 50, 250, 140),
  t1: rect(290, 50, 250, 140),
  t2: rect(290, 200, 250, 140),
  t3: rect(290, 350, 250, 140),
};

/** The dragged card `t1`, its centre at the pointer; without a pointer, the keyboard. */
function args(pointer: { x: number; y: number } | null, at = pointer ?? { x: 0, y: 0 }): Args {
  const droppableRects = new Map(Object.entries(RECTS));
  const droppableContainers = Object.keys(RECTS).map(
    (id) => ({ id, rect: { current: RECTS[id] }, disabled: false }) as DroppableContainer,
  );
  return {
    active: { id: 't1' } as Args['active'],
    collisionRect: rect(at.x - 125, at.y - 70, 250, 140),
    droppableRects,
    droppableContainers,
    pointerCoordinates: pointer,
  };
}

const first = (pointer: { x: number; y: number } | null, at?: { x: number; y: number }) =>
  dropCollision(args(pointer, at))[0]?.id;

describe('dropCollision', () => {
  it('keeps a card dropped under a short column in that column', () => {
    // Level with the tall column's third card, whose corners are the nearest on the board.
    expect(first({ x: 135, y: 420 })).toBe(`${COLUMN_PREFIX}short`);
  });

  it('picks the card under the pointer', () => {
    expect(first({ x: 400, y: 260 })).toBe('t2');
    expect(first({ x: 135, y: 100 })).toBe('s1');
  });

  it('picks the nearest card of the column between two cards', () => {
    // In the 10 px gap between t2 and t3: not the end of the column, and not s1.
    expect(['t2', 't3']).toContain(first({ x: 400, y: 345 }));
  });

  it('means the end of the column below its last card', () => {
    expect(first({ x: 400, y: 560 })).toBe(`${COLUMN_PREFIX}tall`);
  });

  it('falls back to the nearest corners without a pointer (keyboard)', () => {
    expect(first(null, { x: 135, y: 120 })).toBe('s1');
  });
});
