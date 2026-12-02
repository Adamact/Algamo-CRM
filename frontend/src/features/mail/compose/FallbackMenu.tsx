import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

export type FallbackAction = 'eml' | 'mailto' | 'copyText' | 'copyRecipients';

interface FallbackMenuProps {
  disabled: boolean;
  /** The text does not fit in a mailto link. */
  mailtoTooLong: boolean;
  onSelect: (action: FallbackAction) => void;
}

/**
 * **Andra sätt att öppna** (#75): the same prepared email as an .eml file, a mailto link
 * or copied text, for members without a connected mailbox or with desktop Outlook.
 */
export function FallbackMenu({ disabled, mailtoTooLong, onSelect }: FallbackMenuProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const hintId = useId();
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [open]);

  function choose(action: FallbackAction) {
    setOpen(false);
    onSelect(action);
  }

  return (
    <div className="compose__fallbacks" ref={root}>
      <button
        type="button"
        className="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
      >
        {t('mail.compose.otherWays')}
      </button>
      {open && (
        <div
          id={menuId}
          className="compose__menu"
          role="menu"
          aria-label={t('mail.compose.otherWays')}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              // Close the menu only, not the dialog behind it.
              event.stopPropagation();
              setOpen(false);
            }
          }}
        >
          <button
            type="button"
            role="menuitem"
            title={t('mail.compose.emlHint')}
            onClick={() => choose('eml')}
          >
            {t('mail.compose.eml')}
          </button>
          <button
            type="button"
            role="menuitem"
            disabled={mailtoTooLong}
            aria-describedby={mailtoTooLong ? hintId : undefined}
            onClick={() => choose('mailto')}
          >
            {t('mail.compose.mailto')}
          </button>
          {mailtoTooLong && (
            <p id={hintId} className="compose__menu-hint">
              {t('mail.compose.mailtoTooLong')}
            </p>
          )}
          <button type="button" role="menuitem" onClick={() => choose('copyText')}>
            {t('mail.compose.copyText')}
          </button>
          <button type="button" role="menuitem" onClick={() => choose('copyRecipients')}>
            {t('mail.compose.copyRecipients')}
          </button>
        </div>
      )}
    </div>
  );
}
