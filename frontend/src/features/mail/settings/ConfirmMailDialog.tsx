import { type ReactNode, useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import '@/components/records/records.css';
import './mail-settings.css';

interface ConfirmMailDialogProps {
  title: string;
  text: string;
  confirmLabel: string;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
  /** Choices under the text ("Koppla från kalender": keep or remove the meetings, #127). */
  children?: ReactNode;
}

/**
 * The confirmation for "Sluta använda i {organisation}" and "Koppla från Outlook" (#70).
 * The checkbox "Ta även bort mina synkade e-postmeddelanden …" waits for the message
 * tables of #77, so it is not shown yet.
 */
export function ConfirmMailDialog({
  title,
  text,
  confirmLabel,
  busy,
  onConfirm,
  onCancel,
  children,
}: ConfirmMailDialogProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const textId = useId();
  const cancel = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    cancel.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onCancel();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onCancel]);

  return (
    <div className="dialog-backdrop">
      <div
        className="dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={textId}
      >
        <h2 id={titleId}>{title}</h2>
        <p id={textId}>{text}</p>
        {children}
        <div className="dialog__actions">
          <button ref={cancel} type="button" className="button" onClick={onCancel}>
            {t('mail.lifecycle.cancel')}
          </button>
          <button
            type="button"
            className="button mail-settings__danger"
            disabled={busy}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
