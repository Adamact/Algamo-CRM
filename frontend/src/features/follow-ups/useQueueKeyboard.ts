import { type RefObject, useEffect, useRef } from 'react';

import { OPEN_DRAFT_ATTRIBUTE } from './useOpenDraft';

/** The attribute every queue row carries, with the follow-up id as its value. */
export const QUEUE_ROW_ATTRIBUTE = 'data-queue-row';

const TYPING = 'input, textarea, select, [contenteditable=""], [contenteditable="true"]';
const INTERACTIVE = `${TYPING}, button, a, summary`;
/** Where a letter key is text: the shortcuts keep working on a focused checkbox. */
const TEXT_ENTRY =
  'input:not([type="checkbox"]):not([type="radio"]):not([type="button"]):not([type="submit"]),' +
  ' textarea, select, [contenteditable=""], [contenteditable="true"]';

interface QueueKeyboardOptions {
  /** Holds the rows; their DOM order is the j/k order. */
  containerRef: RefObject<HTMLElement | null>;
  activeId: string | null;
  setActiveId: (id: string) => void;
  onOpen: (id: string) => void;
  onToggle: (id: string) => void;
  onHelp: () => void;
}

function rowsIn(container: HTMLElement | null): HTMLElement[] {
  if (!container) return [];
  return Array.from(container.querySelectorAll<HTMLElement>(`[${QUEUE_ROW_ATTRIBUTE}]`));
}

/** A modal (an action dialog, Kortkommandon) owns the keyboard while it is open. */
function dialogOpen(): boolean {
  return document.querySelector('[role="dialog"], [role="alertdialog"]') !== null;
}

/**
 * The queue's keys (#90): `j` / `k` move between rows, `Enter` opens the side panel,
 * `x` selects the row, `o` opens the row's draft (#92) and `?` shows Kortkommandon.
 * Ignored while typing in a field, with a modifier held or while a dialog is open. The row
 * actions' own keys (`s`, `d`) come from FollowUpActionMenu (#91).
 */
export function useQueueKeyboard(options: QueueKeyboardOptions) {
  // The listener is added once; it reads the latest options through the ref.
  const latest = useRef(options);
  useEffect(() => {
    latest.current = options;
  });

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest(TEXT_ENTRY) || dialogOpen()) return;
      const { containerRef, activeId, setActiveId, onOpen, onToggle, onHelp } = latest.current;
      const rows = rowsIn(containerRef.current);
      const focusedRow = target?.closest<HTMLElement>(`[${QUEUE_ROW_ATTRIBUTE}]`) ?? null;
      const current = focusedRow?.getAttribute(QUEUE_ROW_ATTRIBUTE) ?? activeId;

      if (event.key === '?') {
        event.preventDefault();
        onHelp();
        return;
      }
      if (event.key === 'j' || event.key === 'k') {
        if (rows.length === 0) return;
        event.preventDefault();
        const index = rows.findIndex((row) => row.getAttribute(QUEUE_ROW_ATTRIBUTE) === current);
        const next =
          index === -1
            ? 0
            : Math.min(Math.max(index + (event.key === 'j' ? 1 : -1), 0), rows.length - 1);
        const row = rows[next];
        const id = row?.getAttribute(QUEUE_ROW_ATTRIBUTE);
        if (row && id) {
          setActiveId(id);
          row.focus();
        }
        return;
      }
      // Focus on a control outside the rows (a task's checkbox in Uppgifter, a section's
      // "Markera alla"): x, o and Enter are that control's, not the last active row's.
      if (!focusedRow && target?.closest(INTERACTIVE)) return;
      if (!current || !rows.some((row) => row.getAttribute(QUEUE_ROW_ATTRIBUTE) === current)) {
        return;
      }
      if (event.key === 'x') {
        event.preventDefault();
        onToggle(current);
      } else if (event.key === 'o') {
        // **Öppna utkast** of the active row, clicked from this key press so the browser
        // lets the Outlook tab open. A row without the button (a final review) ignores it.
        const row = rows.find((item) => item.getAttribute(QUEUE_ROW_ATTRIBUTE) === current);
        const button = row?.querySelector<HTMLButtonElement>(`[${OPEN_DRAFT_ATTRIBUTE}]`);
        if (!button || button.disabled) return;
        event.preventDefault();
        button.click();
      } else if (event.key === 'Enter' && !target?.closest(INTERACTIVE)) {
        event.preventDefault();
        onOpen(current);
      }
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);
}
