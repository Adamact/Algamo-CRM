import { useSyncExternalStore } from 'react';

import type { RecordEntity } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';

/** The record page that is open (for "Ny uppgift" prefilled with it), and the dialog. */
export interface TaskContext {
  entity: RecordEntity;
  record: RecordRow;
}

interface State {
  open: boolean;
  context: TaskContext | null;
  /** The context the open dialog was started with. */
  prefill: TaskContext | null;
}

let state: State = { open: false, context: null, prefill: null };
const listeners = new Set<() => void>();

function set(next: Partial<State>) {
  state = { ...state, ...next };
  for (const listener of listeners) listener();
}

export function setTaskContext(context: TaskContext | null) {
  set({ context });
}

export function openTaskDialog(prefill: TaskContext | null = state.context) {
  set({ open: true, prefill });
}

export function closeTaskDialog() {
  set({ open: false, prefill: null });
}

export function useTaskDialog(): State {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => state,
  );
}
