import { useEffect, useRef } from 'react';

/**
 * Actions on the open record page that start elsewhere (#51: "Ny anteckning" in ⌘K).
 * The record page switches to the right tab; the tab, mounted then or already, takes the
 * action exactly once. A pending action waits for the tab to mount.
 */
export type RecordAction = 'newNote';

export const ACTION_TABS: Record<RecordAction, string> = { newNote: 'notes' };

let pending: RecordAction | null = null;
const listeners = new Set<(action: RecordAction) => void>();

export function requestRecordAction(action: RecordAction): void {
  pending = action;
  for (const listener of [...listeners]) listener(action);
}

/** The record page: told about every action (to open its tab), without taking it. */
export function useRecordActionListener(handler: (action: RecordAction) => void): void {
  const latest = useRef(handler);
  useEffect(() => {
    latest.current = handler;
  });
  useEffect(() => {
    const listener = (action: RecordAction) => latest.current(action);
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }, []);
}

/** The tab that performs `action`: takes a pending one on mount and later ones as they come. */
export function useTakeRecordAction(action: RecordAction, handler: () => void): void {
  const latest = useRef(handler);
  useEffect(() => {
    latest.current = handler;
  });
  useEffect(() => {
    const take = () => {
      if (pending !== action) return;
      pending = null;
      latest.current();
    };
    take();
    const listener = () => queueMicrotask(take);
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }, [action]);
}
