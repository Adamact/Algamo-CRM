import type { ComponentType } from 'react';

import type { EntityMeta } from '@/api/meta';
import type { TimelineItemData, TimelineRecord, TimelineUser } from '@/api/timeline';

/** What every timeline renderer gets next to its item. */
export interface TimelineRenderContext {
  entity: EntityMeta | undefined;
  /** Every entity's meta, for items about other records (#40: related events). */
  related?: Map<string, EntityMeta>;
  users: Record<string, TimelineUser>;
  records?: Record<string, TimelineRecord>;
  currency: string;
  timeZone: string;
  now: Date;
}

export interface TimelineRendererProps {
  item: TimelineItemData;
  context: TimelineRenderContext;
}

export type TimelineRenderer = ComponentType<TimelineRendererProps>;

const renderers = new Map<string, TimelineRenderer>();

/**
 * Render an item kind (`note`, `email`, …) that another epic adds as a timeline source on
 * the server. Returns the function that removes it again. Kinds without a renderer are
 * not shown.
 */
export function registerTimelineRenderer(kind: string, renderer: TimelineRenderer): () => void {
  renderers.set(kind, renderer);
  return () => {
    if (renderers.get(kind) === renderer) renderers.delete(kind);
  };
}

export function rendererFor(kind: string): TimelineRenderer | undefined {
  return renderers.get(kind);
}
