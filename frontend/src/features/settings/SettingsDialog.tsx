import { type ReactNode, useEffect, useId } from 'react';
import { useTranslation } from 'react-i18next';

import '@/components/records/records.css';

interface SettingsDialogProps {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  busy?: boolean;
  /** Disables the confirm button (e.g. no target chosen yet). */
  invalid?: boolean;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** The modal frame of the settings dialogs: title, body, "Avbryt" and a confirm button. */
export function SettingsDialog({
  title,
  children,
  confirmLabel,
  busy,
  invalid,
  danger,
  onConfirm,
  onCancel,
}: SettingsDialogProps) {
  const { t } = useTranslation();
  const titleId = useId();

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onCancel();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onCancel]);

  return (
    <div className="dialog-backdrop">
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={(event) => {
          event.preventDefault();
          if (!invalid && !busy) onConfirm();
        }}
      >
        <h2 id={titleId}>{title}</h2>
        {children}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('kunderSettings.cancel')}
          </button>
          <button
            type="submit"
            className={danger ? 'button button--danger' : 'button button--primary'}
            disabled={busy || invalid}
          >
            {confirmLabel}
          </button>
        </div>
      </form>
    </div>
  );
}
