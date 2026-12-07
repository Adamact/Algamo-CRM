import { useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import '@/components/records/records.css';

interface CancelImportDialogProps {
  busy: boolean;
  onConfirm: () => void;
  onKeep: () => void;
}

/** "Avbryta importen? Inget har sparats i CRM:et." */
export function CancelImportDialog({ busy, onConfirm, onKeep }: CancelImportDialogProps) {
  const { t } = useTranslation();
  const textId = useId();
  const keep = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    keep.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onKeep();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onKeep]);

  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="alertdialog" aria-modal="true" aria-describedby={textId}>
        <p id={textId}>{t('imports.upload.cancelPrompt')}</p>
        <div className="dialog__actions">
          <button ref={keep} type="button" className="button" onClick={onKeep}>
            {t('imports.upload.cancelKeep')}
          </button>
          <button
            type="button"
            className="button button--primary"
            disabled={busy}
            onClick={onConfirm}
          >
            {t('imports.upload.cancelConfirm')}
          </button>
        </div>
      </div>
    </div>
  );
}
