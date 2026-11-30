import { useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import './records.css';

interface RestoreParentDialogProps {
  /** The parent's entity label, e.g. "företag". */
  parentLabel: string;
  parentName: string;
  onBoth: () => void;
  onOnlyThis: () => void;
  onCancel: () => void;
}

/** "Kopplad {förälder} ”{namn}” ligger också i papperskorgen. Återställ båda?" */
export function RestoreParentDialog({
  parentLabel,
  parentName,
  onBoth,
  onOnlyThis,
  onCancel,
}: RestoreParentDialogProps) {
  const { t } = useTranslation();
  const textId = useId();
  const both = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    both.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onCancel();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onCancel]);

  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="alertdialog" aria-modal="true" aria-describedby={textId}>
        <p id={textId}>{t('trash.parentPrompt', { parent: parentLabel, name: parentName })}</p>
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('trash.cancel')}
          </button>
          <button type="button" className="button" onClick={onOnlyThis}>
            {t('trash.restoreOnlyThis')}
          </button>
          <button ref={both} type="button" className="button button--primary" onClick={onBoth}>
            {t('trash.restoreBoth')}
          </button>
        </div>
      </div>
    </div>
  );
}
