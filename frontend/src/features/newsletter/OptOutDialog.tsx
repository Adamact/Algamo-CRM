import { type FormEvent, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { optOut, type PersonNewsletter } from '@/api/newsletter';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { useOrg } from '@/org/useOrg';

import '@/components/records/records.css';
import './newsletter.css';

interface OptOutDialogProps {
  personId: string;
  onClose: () => void;
  onDone: (result: PersonNewsletter) => void;
}

/**
 * "Avregistrera från nyhetsbrev och utskick" (#139): any member, with an optional note.
 * Every address of the contact is suppressed; only a new double opt-in lifts it.
 */
export function OptOutDialog({ personId, onClose, onDone }: OptOutDialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const ids = useId();
  const panel = useRef<HTMLFormElement>(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useFocusTrap(panel, true, () => {
    if (!busy) onClose();
  });

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onDone(await optOut(organization.slug, personId, note.trim() || null));
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={panel}
        className="dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={ids}
        aria-describedby={`${ids}-explanation`}
        onSubmit={(event) => void onSubmit(event)}
      >
        <h2 id={ids}>{t('newsletter.optOut.title')}</h2>
        <p id={`${ids}-explanation`}>{t('newsletter.optOut.explanation')}</p>
        <div className="newsletter-dialog__field">
          <label htmlFor={`${ids}-note`}>{t('newsletter.optOut.note')}</label>
          <textarea
            id={`${ids}-note`}
            rows={2}
            maxLength={2000}
            placeholder={t('newsletter.optOut.notePlaceholder')}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </div>
        {error && (
          <p className="newsletter-dialog__error" role="alert">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" disabled={busy} onClick={onClose}>
            {t('newsletter.optOut.cancel')}
          </button>
          <button type="submit" className="button button--danger" disabled={busy}>
            {t('newsletter.optOut.confirm')}
          </button>
        </div>
      </form>
    </div>
  );
}
