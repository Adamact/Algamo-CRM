import { useQuery } from '@tanstack/react-query';
import { type FormEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  eraseContact,
  type ErasureCounts,
  type ErasureReason,
  type ErasureResult,
  previewErasure,
} from '@/api/gdpr';
import { ApiError } from '@/lib/api';
import { useOrg } from '@/org/useOrg';

import '@/components/records/records.css';
import './erasure.css';

/** What the admin types to confirm. Not the address: contacts without one exist. */
const CONFIRMATION = 'RADERA';

const REASONS = [
  ['subject_request', 'gdpr.erasure.reasons.subject_request'],
  ['objection', 'gdpr.erasure.reasons.objection'],
  ['retention', 'gdpr.erasure.reasons.retention'],
  ['other', 'gdpr.erasure.reasons.other'],
] as const;

const COUNT_ROWS = [
  ['contacts', 'gdpr.erasure.counts.contacts'],
  ['email_addresses', 'gdpr.erasure.counts.email_addresses'],
  ['notes', 'gdpr.erasure.counts.notes'],
  ['tasks', 'gdpr.erasure.counts.tasks'],
  ['files', 'gdpr.erasure.counts.files'],
  ['email_messages', 'gdpr.erasure.counts.email_messages'],
  ['email_drafts', 'gdpr.erasure.counts.email_drafts'],
  ['follow_ups', 'gdpr.erasure.counts.follow_ups'],
  ['deals_unlinked', 'gdpr.erasure.counts.deals_unlinked'],
  ['quotes_unlinked', 'gdpr.erasure.counts.quotes_unlinked'],
  ['newsletter_consents', 'gdpr.erasure.counts.newsletter_consents'],
  ['history_events', 'gdpr.erasure.counts.history_events'],
] as const satisfies readonly (readonly [keyof ErasureCounts, string])[];

interface ErasureDialogProps {
  contactId: string;
  /** Shown in the title while the contact still exists. */
  contactName: string | null;
  onClose: () => void;
  /** The preselected reason, e.g. "Gallring" from the retention review (#117). */
  defaultReason?: ErasureReason;
  /** Called once the contact is gone (the page it was on no longer exists). */
  onErased: (result: ErasureResult) => void;
}

/**
 * "Radera permanent" (#116): the one hard delete in the CRM, for org admins. Shows what
 * will be removed, asks for a reason and the typed word RADERA, and afterwards lists the
 * notes that were kept because other records share them.
 */
export function ErasureDialog({
  contactId,
  contactName,
  defaultReason = 'subject_request',
  onClose,
  onErased,
}: ErasureDialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const ids = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  const [reason, setReason] = useState<ErasureReason>(defaultReason);
  const [note, setNote] = useState('');
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<ErasureResult | null>(null);
  const preview = useQuery({
    queryKey: ['org', organization.slug, 'gdpr', 'erasure-preview', contactId],
    queryFn: () => previewErasure(organization.slug, contactId),
    gcTime: 0,
    retry: false,
  });

  useEffect(() => {
    cancel.current?.focus();
  }, []);
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape' && !busy) onClose();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [busy, onClose]);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await eraseContact(organization.slug, {
        contact_id: contactId,
        reason,
        note: note.trim() || null,
        confirmation: typed.trim(),
      });
      setDone(result);
      onErased(result);
    } catch (caught) {
      const code = caught instanceof ApiError ? caught.code : '';
      setError(
        code === 'not_found'
          ? t('gdpr.erasure.errors.gone')
          : code === 'erasure_not_configured'
            ? t('gdpr.erasure.errors.notConfigured')
            : t('gdpr.erasure.errors.failed'),
      );
    } finally {
      setBusy(false);
    }
  }

  const counts = preview.data?.counts;
  const title = contactName
    ? t('gdpr.erasure.titleNamed', { name: contactName })
    : t('gdpr.erasure.title');

  if (done) {
    return (
      <div className="dialog-backdrop">
        <div className="dialog erasure" role="dialog" aria-modal="true" aria-labelledby={ids}>
          <h2 id={ids}>{t('gdpr.erasure.doneTitle')}</h2>
          <p role="status">{t('gdpr.erasure.done')}</p>
          <p>{t('gdpr.erasure.mailboxNote')}</p>
          {done.notes_to_review.length > 0 && (
            <>
              <h3>{t('gdpr.erasure.reviewTitle')}</h3>
              <p>{t('gdpr.erasure.reviewHint')}</p>
              <ul>
                {done.notes_to_review.map((item) => (
                  <li key={item.id}>{item.title || t('gdpr.erasure.untitledNote')}</li>
                ))}
              </ul>
            </>
          )}
          <div className="dialog__actions">
            <button type="button" className="button button--primary" onClick={onClose}>
              {t('gdpr.erasure.close')}
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="dialog-backdrop">
      <form
        className="dialog erasure"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={ids}
        aria-describedby={`${ids}-warning`}
        onSubmit={(event) => void onSubmit(event)}
      >
        <h2 id={ids}>{title}</h2>
        <p id={`${ids}-warning`} className="erasure__warning">
          {t('gdpr.erasure.warning')}
        </p>

        {preview.isPending && <p>{t('gdpr.erasure.loading')}</p>}
        {preview.isError && <p role="alert">{t('gdpr.erasure.errors.gone')}</p>}
        {counts && (
          <>
            <table className="erasure__counts">
              <caption>{t('gdpr.erasure.countsTitle')}</caption>
              <tbody>
                {COUNT_ROWS.map(([key, label]) => (
                  <tr key={key}>
                    <th scope="row">{t(label)}</th>
                    <td>{counts[key]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {counts.email_messages_shared > 0 && (
              <p className="erasure__hint">
                {t('gdpr.erasure.sharedMessages', { count: counts.email_messages_shared })}
              </p>
            )}
            {counts.notes_to_review > 0 && (
              <p className="erasure__hint">
                {t('gdpr.erasure.keptNotes', { count: counts.notes_to_review })}
              </p>
            )}
            <p className="erasure__hint">{t('gdpr.erasure.mailboxNote')}</p>
          </>
        )}

        <label htmlFor={`${ids}-reason`}>{t('gdpr.erasure.reason')}</label>
        <select
          id={`${ids}-reason`}
          value={reason}
          onChange={(event) => setReason(event.target.value as ErasureReason)}
        >
          {REASONS.map(([value, label]) => (
            <option key={value} value={value}>
              {t(label)}
            </option>
          ))}
        </select>

        <label htmlFor={`${ids}-note`}>{t('gdpr.erasure.note')}</label>
        <textarea
          id={`${ids}-note`}
          rows={2}
          maxLength={500}
          value={note}
          onChange={(event) => setNote(event.target.value)}
          aria-describedby={`${ids}-note-hint`}
        />
        <p id={`${ids}-note-hint`} className="erasure__hint">
          {t('gdpr.erasure.noteHint')}
        </p>

        <label htmlFor={`${ids}-confirm`}>
          {t('gdpr.erasure.confirmLabel', { word: CONFIRMATION })}
        </label>
        <input
          id={`${ids}-confirm`}
          type="text"
          autoComplete="off"
          spellCheck={false}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />

        {error && (
          <p className="erasure__warning" role="alert">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button ref={cancel} type="button" className="button" disabled={busy} onClick={onClose}>
            {t('gdpr.erasure.cancel')}
          </button>
          <button
            type="submit"
            className="button erasure__confirm"
            disabled={busy || !counts || typed.trim() !== CONFIRMATION}
          >
            {t('gdpr.erasure.confirm')}
          </button>
        </div>
      </form>
    </div>
  );
}
