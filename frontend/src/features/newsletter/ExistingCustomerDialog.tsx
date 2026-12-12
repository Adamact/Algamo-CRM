import { type FormEvent, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type PersonNewsletter, setExistingCustomer } from '@/api/newsletter';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { useOrg } from '@/org/useOrg';

import '@/components/records/records.css';
import './newsletter.css';

interface ExistingCustomerDialogProps {
  personId: string;
  onClose: () => void;
  onDone: (result: PersonNewsletter) => void;
}

/**
 * "Markera som befintlig kund" (#139): the existing-customer rule of the Swedish marketing
 * law. The member attests that a free opt-out was offered when the address was collected;
 * the server also requires the company to be a customer and shows why not inline.
 */
export function ExistingCustomerDialog({ personId, onClose, onDone }: ExistingCustomerDialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const ids = useId();
  const panel = useRef<HTMLFormElement>(null);
  const [since, setSince] = useState(() => formatDate(new Date()));
  const [offered, setOffered] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useFocusTrap(panel, true, () => {
    if (!busy) onClose();
  });

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!offered || !since) return;
    setBusy(true);
    setError(null);
    try {
      onDone(
        await setExistingCustomer(organization.slug, personId, {
          customer_since: since,
          opt_out_offered_at_collection: true,
        }),
      );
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
        role="dialog"
        aria-modal="true"
        aria-labelledby={ids}
        onSubmit={(event) => void onSubmit(event)}
      >
        <h2 id={ids}>{t('newsletter.existingCustomer.title')}</h2>
        <p className="newsletter-dialog__rule">{t('newsletter.existingCustomer.rule')}</p>
        <div className="newsletter-dialog__field">
          <label htmlFor={`${ids}-since`}>{t('newsletter.existingCustomer.since')}</label>
          <input
            id={`${ids}-since`}
            type="date"
            required
            value={since}
            onChange={(event) => setSince(event.target.value)}
          />
        </div>
        <div className="newsletter-dialog__check">
          <input
            id={`${ids}-offered`}
            type="checkbox"
            required
            checked={offered}
            onChange={(event) => setOffered(event.target.checked)}
          />
          <label htmlFor={`${ids}-offered`}>{t('newsletter.existingCustomer.offered')}</label>
        </div>
        {error && (
          <p className="newsletter-dialog__error" role="alert">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" disabled={busy} onClick={onClose}>
            {t('newsletter.existingCustomer.cancel')}
          </button>
          <button
            type="submit"
            className="button button--primary"
            disabled={busy || !offered || !since}
          >
            {t('newsletter.existingCustomer.confirm')}
          </button>
        </div>
      </form>
    </div>
  );
}
