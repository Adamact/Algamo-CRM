import { X } from 'lucide-react';
import { type ReactNode, type RefObject, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface MobileDrawerProps {
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  /** Gets focus back when the drawer closes (the "Meny" button). */
  returnFocusTo?: RefObject<HTMLElement | null>;
}

/**
 * The sidebar as a modal drawer on narrow screens. Closes on Esc and on the backdrop;
 * focus is trapped inside while open and returns to the "Meny" button afterwards.
 */
export function MobileDrawer({ open, onClose, children, returnFocusTo }: MobileDrawerProps) {
  const { t } = useTranslation();
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const returnTarget = returnFocusTo?.current ?? (document.activeElement as HTMLElement | null);
    const panel = panelRef.current;
    panel?.querySelector<HTMLElement>(FOCUSABLE)?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== 'Tab' || !panel) return;
      const focusable = [...panel.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (!first || !last) return;
      const active = document.activeElement;
      if (event.shiftKey && (active === first || !panel.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !panel.contains(active))) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      returnTarget?.focus?.();
    };
  }, [open, onClose, returnFocusTo]);

  if (!open) return null;

  return (
    <div className="drawer">
      <div className="drawer__backdrop" onClick={onClose} aria-hidden="true" />
      <div
        className="drawer__panel"
        role="dialog"
        aria-modal="true"
        aria-label={t('shell.menu')}
        ref={panelRef}
      >
        <button
          type="button"
          className="icon-button drawer__close"
          onClick={onClose}
          aria-label={t('shell.closeMenu')}
        >
          <X aria-hidden="true" size={18} />
        </button>
        {children}
      </div>
    </div>
  );
}
