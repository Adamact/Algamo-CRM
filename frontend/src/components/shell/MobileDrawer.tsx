import { X } from 'lucide-react';
import { type ReactNode, type RefObject, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';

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

  useFocusTrap(panelRef, open, onClose, { returnFocusTo });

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
