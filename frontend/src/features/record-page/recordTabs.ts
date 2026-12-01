import type { ComponentType, ReactNode } from 'react';

import type { RecordEntity } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';

export interface RecordTabProps {
  entity: RecordEntity;
  record: RecordRow;
}

export interface RecordTab {
  id: string;
  entityTypes: RecordEntity[];
  /** Catalogue key of the tab's name. */
  labelKey: string;
  component: ComponentType<RecordTabProps>;
  /** Lower first; Historik is 0. */
  order: number;
  /** Only for some records, e.g. Sponsring on sponsorship deals (#49); all when absent. */
  isVisible?: (record: RecordRow) => boolean;
}

const tabs = new Map<string, RecordTab>();

/**
 * Add a tab to record pages (#39) without editing the page: Anteckningar (#40),
 * Uppgifter (#41), E-post (MAIL). Returns the function that removes it again.
 */
export function registerRecordTab(tab: RecordTab): () => void {
  tabs.set(tab.id, tab);
  return () => {
    if (tabs.get(tab.id) === tab) tabs.delete(tab.id);
  };
}

export function tabsFor(entity: RecordEntity): RecordTab[] {
  return [...tabs.values()]
    .filter((tab) => tab.entityTypes.includes(entity))
    .sort((a, b) => a.order - b.order);
}

export interface RecordHeaderAction {
  id: string;
  entityTypes: RecordEntity[];
  render: (props: RecordTabProps) => ReactNode;
}

const actions = new Map<string, RecordHeaderAction>();

/** An action in the record page header, e.g. the favourite star (#43). */
export function registerRecordHeaderAction(action: RecordHeaderAction): () => void {
  actions.set(action.id, action);
  return () => {
    if (actions.get(action.id) === action) actions.delete(action.id);
  };
}

export function headerActionsFor(entity: RecordEntity): RecordHeaderAction[] {
  return [...actions.values()].filter((action) => action.entityTypes.includes(entity));
}
