import { useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import '@/components/records/records.css';

interface PersonalIdGuardDialogProps {
  header: string;
  /** Org admins may import the column anyway (stored and audited by the API). */
  canImport: boolean;
  busy: boolean;
  error: string | null;
  onSkip: () => void;
  onImport: () => void;
}

/**
 * The personnummer column guard (#57), before anything is staged: skipping (the default)
 * sets the column to "Ignorera", so its values never leave the browser.
 */
export function PersonalIdGuardDialog({
  header,
  canImport,
  busy,
  error,
  onSkip,
  onImport,
}: PersonalIdGuardDialogProps) {
  const { t } = useTranslation();
  const textId = useId();
  const skip = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    skip.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onSkip();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onSkip]);

  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="alertdialog" aria-modal="true" aria-describedby={textId}>
        <p id={textId}>{t('imports.map.guard.prompt', { header })}</p>
        {!canImport && <p>{t('imports.map.guard.askAdmin')}</p>}
        {error && (
          <p className="import-upload__notice" role="alert">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          {canImport && (
            <button type="button" className="button" disabled={busy} onClick={onImport}>
              {t('imports.map.guard.importAnyway')}
            </button>
          )}
          <button
            ref={skip}
            type="button"
            className="button button--primary"
            disabled={busy}
            onClick={onSkip}
          >
            {t('imports.map.guard.skip')}
          </button>
        </div>
      </div>
    </div>
  );
}
