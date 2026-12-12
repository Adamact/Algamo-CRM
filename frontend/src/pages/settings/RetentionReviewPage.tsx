import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useCallback, useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useFocusTrap } from '@/lib/useFocusTrap';
import type { NoteToReview } from '@/api/gdpr';
import { usePrivacySettings } from '@/api/privacy';
import {
  eraseFlaggedContacts,
  fetchRetentionReview,
  type FlaggedContact,
  keepContacts,
  retentionKey,
} from '@/api/retention';
import { ErasureDialog } from '@/components/privacy/ErasureDialog';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { intlLocale } from '@/i18n/locale';

import '@/components/privacy/erasure.css';
import '@/components/records/records.css';
import '@/pages/admin/admin.css';
import './settings.css';

const CONFIRMATION = 'RADERA';

const SOURCE_LABELS = {
  manual: 'fields.person.data_source.manual',
  import: 'fields.person.data_source.import',
  email: 'fields.person.data_source.email',
  web_form: 'fields.person.data_source.web_form',
  referral: 'fields.person.data_source.referral',
  event: 'fields.person.data_source.event',
  other: 'fields.person.data_source.other',
} as const;

const BASIS_LABELS = {
  legitimate_interest: 'fields.person.legal_basis.legitimate_interest',
  contract: 'fields.person.legal_basis.contract',
  consent: 'fields.person.legal_basis.consent',
  legal_obligation: 'fields.person.legal_basis.legal_obligation',
  other: 'fields.person.legal_basis.other',
} as const;

/** The date `months` from today as YYYY-MM-DD (the default "Behåll till"). */
function monthsFromToday(months: number): string {
  const date = new Date();
  date.setMonth(date.getMonth() + months);
  return date.toISOString().slice(0, 10);
}

/**
 * Inställningar → Integritet → Gallring (#117): contacts with no activity for the
 * organization's retention period. An admin keeps them (date and reason) or erases them
 * permanently; the CRM only flags and never deletes on its own.
 */
export function RetentionReviewPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const allowed = usePermission('gdpr.erase');
  const toast = useToast();
  const queryClient = useQueryClient();
  const settings = usePrivacySettings();
  const key = retentionKey(organization.slug);
  const review = useQuery({
    queryKey: key,
    queryFn: () => fetchRetentionReview(organization.slug),
    enabled: allowed,
  });
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [keeping, setKeeping] = useState<string[] | null>(null);
  const [erasingOne, setErasingOne] = useState<FlaggedContact | null>(null);
  const [erasingMany, setErasingMany] = useState<string[] | null>(null);
  const [reviewNotes, setReviewNotes] = useState<NoteToReview[]>([]);

  const refresh = useCallback(() => {
    setSelected(new Set());
    void queryClient.invalidateQueries({ queryKey: key });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the key follows the slug
  }, [queryClient, organization.slug]);

  if (!allowed) return <NotFoundPage />;

  const privacyPath = orgPath(organization.slug, '/settings/privacy');
  const header = (
    <PageHeader
      title={t('retention.title')}
      breadcrumbs={[{ label: t('privacy.settings.title'), to: privacyPath }]}
    />
  );
  if (review.isPending) return header;
  if (review.isError) {
    return (
      <>
        {header}
        <p role="alert">{t('errors.generic')}</p>
      </>
    );
  }

  const { contacts, bulk_limit: limit } = review.data;
  const chosen = contacts.filter((contact) => selected.has(contact.id)).map((c) => c.id);
  const tooMany = chosen.length > limit;
  const dateFormat = new Intl.DateTimeFormat(intlLocale(), {
    dateStyle: 'medium',
    timeZone: organization.time_zone,
  });

  function toggle(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <>
      {header}
      <p className="settings-form__hint">
        {t('retention.intro', { months: settings.data?.stale_after_months ?? 24 })}
      </p>

      {reviewNotes.length > 0 && (
        <div className="settings-form__field" role="status">
          <strong>{t('gdpr.erasure.reviewTitle')}</strong>
          <span className="settings-form__hint">{t('gdpr.erasure.reviewHint')}</span>
          <ul>
            {reviewNotes.map((note) => (
              <li key={note.id}>{note.title || t('gdpr.erasure.untitledNote')}</li>
            ))}
          </ul>
        </div>
      )}

      {contacts.length === 0 ? (
        <p role="status">{t('retention.empty')}</p>
      ) : (
        <>
          <div className="retention__bulk">
            <span>{t('retention.selected', { count: chosen.length })}</span>
            <button
              type="button"
              className="button"
              disabled={chosen.length === 0 || tooMany}
              onClick={() => setKeeping(chosen)}
            >
              {t('retention.keep')}
            </button>
            <button
              type="button"
              className="button erasure__confirm"
              disabled={chosen.length === 0 || tooMany}
              onClick={() => setErasingMany(chosen)}
            >
              {t('gdpr.erasure.action')}
            </button>
            {tooMany && <span role="alert">{t('retention.tooMany', { limit })}</span>}
          </div>
          <table className="admin__table retention__table">
            <thead>
              <tr>
                <th scope="col">
                  <input
                    type="checkbox"
                    aria-label={t('retention.selectAll')}
                    checked={chosen.length === contacts.length}
                    onChange={(event) =>
                      setSelected(
                        new Set(event.target.checked ? contacts.map((contact) => contact.id) : []),
                      )
                    }
                  />
                </th>
                <th scope="col">{t('retention.columns.name')}</th>
                <th scope="col">{t('retention.columns.company')}</th>
                <th scope="col">{t('retention.columns.lastActivity')}</th>
                <th scope="col">{t('retention.columns.source')}</th>
                <th scope="col">{t('retention.columns.legalBasis')}</th>
                <th scope="col">{t('retention.columns.actions')}</th>
              </tr>
            </thead>
            <tbody>
              {contacts.map((contact) => {
                const name = contact.name ?? t('retention.unnamed');
                return (
                  <tr key={contact.id}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={t('retention.select', { name })}
                        checked={selected.has(contact.id)}
                        onChange={() => toggle(contact.id)}
                      />
                    </td>
                    <td>
                      <Link to={orgPath(organization.slug, `/people/${contact.id}`)}>{name}</Link>
                    </td>
                    <td>{contact.company_name ?? '–'}</td>
                    <td>{dateFormat.format(new Date(contact.last_activity_at))}</td>
                    <td>{t(SOURCE_LABELS[contact.data_source])}</td>
                    <td>{t(BASIS_LABELS[contact.legal_basis])}</td>
                    <td>
                      <button
                        type="button"
                        className="button button--small"
                        onClick={() => setKeeping([contact.id])}
                      >
                        {t('retention.keepNamed', { name })}
                      </button>{' '}
                      <button
                        type="button"
                        className="button button--small"
                        onClick={() => setErasingOne(contact)}
                      >
                        {t('retention.eraseNamed', { name })}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      )}

      {keeping && (
        <KeepDialog
          count={keeping.length}
          onCancel={() => setKeeping(null)}
          onKeep={async (keepUntil, reason) => {
            await keepContacts(organization.slug, {
              contact_ids: keeping,
              keep_until: keepUntil,
              reason,
            });
            setKeeping(null);
            toast({ message: t('retention.kept', { count: keeping.length }) });
            refresh();
          }}
        />
      )}
      {erasingOne && (
        <ErasureDialog
          contactId={erasingOne.id}
          contactName={erasingOne.name}
          defaultReason="retention"
          onClose={() => {
            setErasingOne(null);
            refresh();
          }}
          onErased={() => undefined}
        />
      )}
      {erasingMany && (
        <BulkEraseDialog
          count={erasingMany.length}
          onCancel={() => setErasingMany(null)}
          onErase={async (confirmation) => {
            const result = await eraseFlaggedContacts(organization.slug, {
              contact_ids: erasingMany,
              confirmation,
            });
            setErasingMany(null);
            setReviewNotes(result.notes_to_review);
            toast({ message: t('retention.erased', { count: result.erased }) });
            refresh();
          }}
        />
      )}
    </>
  );
}

function KeepDialog({
  count,
  onKeep,
  onCancel,
}: {
  count: number;
  onKeep: (keepUntil: string, reason: string) => Promise<void>;
  onCancel: () => void;
}) {
  const dialogPanel = useRef<HTMLFormElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onCancel);
  const { t } = useTranslation();
  const ids = useId();
  const [until, setUntil] = useState(() => monthsFromToday(12));
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setFailed(false);
    try {
      await onKeep(until, reason.trim());
    } catch {
      setFailed(true);
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={dialogPanel}
        className="dialog erasure"
        role="dialog"
        aria-modal="true"
        aria-labelledby={ids}
        onSubmit={(event) => void onSubmit(event)}
      >
        <h2 id={ids}>{t('retention.keepTitle', { count })}</h2>
        <label htmlFor={`${ids}-until`}>{t('retention.keepUntil')}</label>
        <input
          id={`${ids}-until`}
          type="date"
          required
          value={until}
          onChange={(event) => setUntil(event.target.value)}
        />
        <label htmlFor={`${ids}-reason`}>{t('retention.keepReason')}</label>
        <textarea
          id={`${ids}-reason`}
          rows={2}
          maxLength={500}
          required
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
        <p className="erasure__hint">{t('retention.keepHint')}</p>
        {failed && <p role="alert">{t('retention.failed')}</p>}
        <div className="dialog__actions">
          <button type="button" className="button" disabled={busy} onClick={onCancel}>
            {t('gdpr.erasure.cancel')}
          </button>
          <button
            type="submit"
            className="button button--primary"
            disabled={busy || !until || !reason.trim()}
          >
            {t('retention.keep')}
          </button>
        </div>
      </form>
    </div>
  );
}

function BulkEraseDialog({
  count,
  onErase,
  onCancel,
}: {
  count: number;
  onErase: (confirmation: string) => Promise<void>;
  onCancel: () => void;
}) {
  const dialogPanel = useRef<HTMLFormElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onCancel);
  const { t } = useTranslation();
  const ids = useId();
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setFailed(false);
    try {
      await onErase(typed.trim());
    } catch {
      setFailed(true);
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={dialogPanel}
        className="dialog erasure"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={ids}
        aria-describedby={`${ids}-warning`}
        onSubmit={(event) => void onSubmit(event)}
      >
        <h2 id={ids}>{t('retention.eraseTitle', { count })}</h2>
        <p id={`${ids}-warning`} className="erasure__warning">
          {t('gdpr.erasure.warning')}
        </p>
        <p className="erasure__hint">{t('retention.eraseHint')}</p>
        <p className="erasure__hint">{t('gdpr.erasure.mailboxNote')}</p>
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
        {failed && (
          <p className="erasure__warning" role="alert">
            {t('gdpr.erasure.errors.failed')}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" disabled={busy} onClick={onCancel}>
            {t('gdpr.erasure.cancel')}
          </button>
          <button
            type="submit"
            className="button erasure__confirm"
            disabled={busy || typed.trim() !== CONFIRMATION}
          >
            {t('gdpr.erasure.confirm')}
          </button>
        </div>
      </form>
    </div>
  );
}
