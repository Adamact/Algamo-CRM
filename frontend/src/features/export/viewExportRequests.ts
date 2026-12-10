import { useEffect, useRef } from 'react';

const listeners = new Set<() => void>();

/** ⌘K "Exportera vy" (#64): the open list's table opens its export dialog. */
export function requestViewExport(): void {
  for (const listener of [...listeners]) listener();
}

/** Whether a list that can be exported is open (the command is shown only then). */
export function canRequestViewExport(): boolean {
  return listeners.size > 0;
}

/** The record table listens while it is mounted and the user may export. */
export function useViewExportRequests(open: () => void, enabled: boolean): void {
  const latest = useRef(open);
  useEffect(() => {
    latest.current = open;
  });
  useEffect(() => {
    if (!enabled) return undefined;
    const listener = () => latest.current();
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }, [enabled]);
}
