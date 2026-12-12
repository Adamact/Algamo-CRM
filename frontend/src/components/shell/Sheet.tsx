import { X } from 'lucide-react';
import { type ReactNode, type RefObject, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';

interface SheetProps {
  /** The visible heading, also the dialog's name. */
  title: string;
  onClose: () => void;
  /**
   * `bottom`: a sheet from the bottom edge; `full`: the whole screen (field editors);
   * `side`: a panel at the right edge (Översikt's lists, #98).
   */
  variant?: 'bottom' | 'full' | 'side';
  children: ReactNode;
  /** Pinned below the content, e.g. "Visa resultat". */
  footer?: ReactNode;
  /** Gets focus back on close; by default whatever had focus when the sheet opened. */
  returnFocusTo?: RefObject<HTMLElement | null>;
  /** The content brings its own heading and close button (the follow-up panel). */
  hideHeader?: boolean;
}

/**
 * A modal sheet on phones (#132): "Filter och sortering" from the bottom, a field editor
 * or the follow-up panel full screen. Rendered only while open (the caller decides);
 * focus moves in (to the close button, or to an editor's own input), stays inside, Esc
 * and the backdrop close it, and focus returns afterwards.
 */
export function Sheet({
  title,
  onClose,
  variant = 'bottom',
  children,
  footer,
  returnFocusTo,
  hideHeader = false,
}: SheetProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  // What had focus before the content's own effects moved it (e.g. to an editor's input).
  const [opener] = useState(() => document.activeElement as HTMLElement | null);
  const openerRef = useRef(opener);
  useFocusTrap(panelRef, true, onClose, { returnFocusTo: returnFocusTo ?? openerRef });

  return createPortal(
    <div className={`sheet sheet--${variant}`}>
      <div className="sheet__backdrop" onClick={onClose} aria-hidden="true" />
      <div
        ref={panelRef}
        className="sheet__panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby={hideHeader ? undefined : titleId}
        aria-label={hideHeader ? title : undefined}
      >
        {!hideHeader && (
          <div className="sheet__header">
            <h2 id={titleId} className="sheet__title">
              {title}
            </h2>
            <button
              type="button"
              className="icon-button sheet__close"
              onClick={onClose}
              aria-label={t('mobile.close')}
            >
              <X aria-hidden="true" size={20} />
            </button>
          </div>
        )}
        <div className="sheet__body">{children}</div>
        {footer && <div className="sheet__footer">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
