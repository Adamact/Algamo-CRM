import { type RefObject, useEffect, useEffectEvent } from 'react';

export const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** The open traps, innermost last: only it handles keys, so Esc closes one dialog (#286). */
const openTraps: symbol[] = [];

interface FocusTrapOptions {
  /** Gets focus back when the trap ends (e.g. the button that opened it). */
  returnFocusTo?: RefObject<HTMLElement | null>;
}

/**
 * A modal's keyboard contract (the mobile drawer, bottom sheets and full-screen editors,
 * #9, #132): the first focusable element gets focus (unless the content already focused
 * one of its own, such as an editor's input), Tab and Shift+Tab stay inside `panelRef`,
 * Esc calls `onClose`, and focus returns to where it was afterwards.
 */
export function useFocusTrap(
  panelRef: RefObject<HTMLElement | null>,
  active: boolean,
  onClose: () => void,
  { returnFocusTo }: FocusTrapOptions = {},
): void {
  const close = useEffectEvent(onClose);

  useEffect(() => {
    if (!active) return;
    const returnTarget = returnFocusTo?.current ?? (document.activeElement as HTMLElement | null);
    const trap = Symbol('focus-trap');
    openTraps.push(trap);
    const panel = panelRef.current;
    // Child effects run first: an editor that focused its input keeps that focus.
    if (panel && !panel.contains(document.activeElement)) {
      panel.querySelector<HTMLElement>(FOCUSABLE)?.focus();
    }

    function onKeyDown(event: KeyboardEvent) {
      // A dialog opened from this one has the keys until it closes.
      if (openTraps[openTraps.length - 1] !== trap) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
        return;
      }
      if (event.key !== 'Tab' || !panel) return;
      const focusable = [...panel.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (!first || !last) return;
      const current = document.activeElement;
      if (event.shiftKey && (current === first || !panel.contains(current))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (current === last || !panel.contains(current))) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      openTraps.splice(openTraps.indexOf(trap), 1);
      returnTarget?.focus?.();
    };
  }, [active, panelRef, returnFocusTo]);
}
