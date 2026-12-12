import { type FormEvent, useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';
import type { ViewVisibility } from '@/api/views';
import { ApiError } from '@/lib/api';
import { usePermission } from '@/org/usePermission';

interface SaveViewDialogProps {
  title: string;
  initialName?: string;
  /** Rename only asks for the name. */
  askVisibility?: boolean;
  onSave: (name: string, visibility: ViewVisibility) => Promise<void>;
  onClose: () => void;
}

/** Namn and Synlighet for `+ Ny vy`, `Spara som ny vy` and `Byt namn` (#43). */
export function SaveViewDialog({
  title,
  initialName = '',
  askVisibility = true,
  onSave,
  onClose,
}: SaveViewDialogProps) {
  const dialogPanel = useRef<HTMLFormElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const canShare = usePermission('records.write');
  const titleId = useId();
  const nameId = useId();
  const [name, setName] = useState(initialName);
  const [visibility, setVisibility] = useState<ViewVisibility>('private');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await onSave(name.trim(), visibility);
      onClose();
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.code === 'view_name_taken'
          ? t('views.nameTaken')
          : t('errors.generic'),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={dialogPanel}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={(event) => void submit(event)}
      >
        <h2 id={titleId} className="company-dialog__title">
          {title}
        </h2>
        <label htmlFor={nameId}>{t('views.name')}</label>
        <input
          id={nameId}
          value={name}
          maxLength={100}
          autoFocus
          onChange={(event) => setName(event.target.value)}
        />
        {askVisibility && (
          <fieldset className="views__visibility">
            <legend>{t('views.visibility')}</legend>
            <label>
              <input
                type="radio"
                name="visibility"
                checked={visibility === 'organization'}
                disabled={!canShare}
                onChange={() => setVisibility('organization')}
              />{' '}
              {t('views.sharedOption')}
            </label>
            <label>
              <input
                type="radio"
                name="visibility"
                checked={visibility === 'private'}
                onChange={() => setVisibility('private')}
              />{' '}
              {t('views.privateOption')}
            </label>
          </fieldset>
        )}
        {error && (
          <p role="alert" className="views__error">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('views.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy || !name.trim()}>
            {t('views.save')}
          </button>
        </div>
      </form>
    </div>
  );
}
