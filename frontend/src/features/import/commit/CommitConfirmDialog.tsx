import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { SummaryLine } from './commitLabels';

import '@/components/records/records.css';

interface CommitConfirmDialogProps {
  lines: SummaryLine[];
  /** With planned updates the checkbox "Jag förstår…" must be ticked. */
  updates: boolean;
  busy: boolean;
  error: string | null;
  onConfirm: (confirmUpdates: boolean) => void;
  onKeep: () => void;
}

/** "Starta importen?": the summary again, then "Starta import". */
export function CommitConfirmDialog({
  lines,
  updates,
  busy,
  error,
  onConfirm,
  onKeep,
}: CommitConfirmDialogProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const keep = useRef<HTMLButtonElement>(null);
  const [understood, setUnderstood] = useState(false);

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
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>{t('imports.commit.confirm.title')}</h2>
        <ul className="import-commit__lines">
          {lines.map((line) => (
            <li key={line.key}>{line.text}</li>
          ))}
        </ul>
        {updates && (
          <label className="import-commit__understood">
            <input
              type="checkbox"
              checked={understood}
              onChange={(event) => setUnderstood(event.target.checked)}
            />{' '}
            {t('imports.commit.confirm.updates')}
          </label>
        )}
        {error && <p role="alert">{error}</p>}
        <div className="dialog__actions">
          <button ref={keep} type="button" className="button" onClick={onKeep}>
            {t('imports.commit.confirm.keep')}
          </button>
          <button
            type="button"
            className="button button--primary"
            disabled={busy || (updates && !understood)}
            onClick={() => onConfirm(updates && understood)}
          >
            {t('imports.commit.start')}
          </button>
        </div>
      </div>
    </div>
  );
}
