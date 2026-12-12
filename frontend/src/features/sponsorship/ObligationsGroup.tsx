import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createFromPackage,
  createObligation,
  dealObligationsKey,
  deleteObligation,
  type Obligation,
  OBLIGATION_TYPES,
  type ObligationStatus,
  type ObligationType,
  useDealObligations,
} from '@/api/obligations';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { patchRecord, useRefreshRecord } from '@/api/patchRecord';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { formatShortDate } from '@/lib/dates';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

export const OBLIGATION_TYPE_KEYS = {
  logo_placement: 'fields.sponsor_obligation.type.logo_placement',
  social_media_post: 'fields.sponsor_obligation.type.social_media_post',
  event: 'fields.sponsor_obligation.type.event',
  website_logo: 'fields.sponsor_obligation.type.website_logo',
  other: 'fields.sponsor_obligation.type.other',
} as const;
export const OBLIGATION_STATUS_KEYS = {
  planned: 'fields.sponsor_obligation.status.planned',
  in_progress: 'fields.sponsor_obligation.status.in_progress',
  delivered: 'fields.sponsor_obligation.status.delivered',
  cancelled: 'fields.sponsor_obligation.status.cancelled',
} as const;
const STATUSES = Object.keys(OBLIGATION_STATUS_KEYS) as ObligationStatus[];

/** "Motprestationer" on a sponsorship deal (#50). */
export function ObligationsGroup({
  dealId,
  readOnly,
  hasPackage,
}: {
  dealId: string;
  readOnly: boolean;
  hasPackage: boolean;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const toast = useToast();
  const refreshDeal = useRefreshRecord('deal');
  const obligations = useDealObligations(dealId);
  const [adding, setAdding] = useState(false);
  const [fromPackage, setFromPackage] = useState(false);
  const rows = obligations.data?.obligations ?? [];

  async function run(action: () => Promise<unknown>) {
    try {
      await action();
      await queryClient.invalidateQueries({
        queryKey: dealObligationsKey(organization.slug, dealId),
      });
      await queryClient.invalidateQueries({
        queryKey: ['org', organization.slug, 'records', 'sponsor_obligation'],
      });
      await refreshDeal(dealId);
      return true;
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
      return false;
    }
  }

  function setStatus(row: Obligation, status: ObligationStatus) {
    void run(() =>
      patchRecord(organization.slug, 'sponsor_obligation', row.id, [
        { field: 'status', expected: row.status, value: status },
      ]),
    );
  }

  return (
    <section className="sponsorship__contributions">
      <h2>{t('obligations.title')}</h2>
      {rows.length === 0 ? (
        <p className="record-page__muted">{t('obligations.empty')}</p>
      ) : (
        <table className="sponsorship__obligations-table">
          <thead>
            <tr>
              <th scope="col">{t('fields.sponsor_obligation.type.label')}</th>
              <th scope="col">{t('fields.sponsor_obligation.description.label')}</th>
              <th scope="col">{t('fields.sponsor_obligation.due_date.label')}</th>
              <th scope="col">{t('fields.sponsor_obligation.status.label')}</th>
              <th scope="col">{t('fields.sponsor_obligation.responsible.label')}</th>
              <th scope="col">{t('obligations.evidence')}</th>
              {!readOnly && <th scope="col" aria-label={t('obligations.actions')} />}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} className={row.overdue ? 'sponsorship__overdue' : undefined}>
                <td>{t(OBLIGATION_TYPE_KEYS[row.type])}</td>
                <td>{row.description}</td>
                <td>{row.due_date ? formatShortDate(row.due_date) : ''}</td>
                <td>
                  {readOnly ? (
                    t(OBLIGATION_STATUS_KEYS[row.status])
                  ) : (
                    <select
                      aria-label={t('obligations.statusFor', { description: row.description })}
                      value={row.status}
                      onChange={(e) => setStatus(row, e.target.value as ObligationStatus)}
                    >
                      {STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {t(OBLIGATION_STATUS_KEYS[s])}
                        </option>
                      ))}
                    </select>
                  )}
                </td>
                <td>{row.owner?.name ?? ''}</td>
                <td>
                  {row.evidence_url && (
                    <a href={row.evidence_url} target="_blank" rel="noopener noreferrer">
                      {t('obligations.evidenceLink')}
                    </a>
                  )}
                </td>
                {!readOnly && (
                  <td>
                    <button
                      type="button"
                      className="button button--link"
                      onClick={() => void run(() => deleteObligation(organization.slug, row.id))}
                    >
                      {t('sponsorship.remove')}
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!readOnly && (
        <div className="sponsorship__form-actions">
          <button type="button" className="button" onClick={() => setAdding(true)}>
            {t('obligations.add')}
          </button>
          {hasPackage && (
            <button type="button" className="button" onClick={() => setFromPackage(true)}>
              {t('obligations.fromPackage')}
            </button>
          )}
        </div>
      )}
      {adding && (
        <NewObligationForm
          onCancel={() => setAdding(false)}
          onSave={async (body) => {
            if (await run(() => createObligation(organization.slug, dealId, body))) {
              setAdding(false);
            }
          }}
        />
      )}
      {fromPackage && obligations.data && (
        <FromPackageDialog
          defaultStart={obligations.data.default_season_start}
          onCancel={() => setFromPackage(false)}
          onSave={async (start) => {
            let created = 0;
            const ok = await run(async () => {
              created = (await createFromPackage(organization.slug, dealId, start)).created.length;
            });
            if (ok) {
              setFromPackage(false);
              toast({ message: t('obligations.created', { count: created }) });
            }
          }}
        />
      )}
    </section>
  );
}

function NewObligationForm({
  onSave,
  onCancel,
}: {
  onSave: (body: {
    type: ObligationType;
    description: string;
    due_date: string | null;
  }) => Promise<void>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ids = { type: useId(), description: useId(), due: useId() };
  const [type, setType] = useState<ObligationType>('logo_placement');
  const [description, setDescription] = useState('');
  const [due, setDue] = useState('');
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!description.trim()) return setError(t('sponsorship.descriptionRequired'));
    setError(null);
    await onSave({ type, description: description.trim(), due_date: due || null });
  }

  return (
    <form className="sponsorship__form" onSubmit={submit} noValidate>
      <fieldset>
        <label htmlFor={ids.type}>
          <span>{t('fields.sponsor_obligation.type.label')}</span>
          <select
            id={ids.type}
            value={type}
            onChange={(e) => setType(e.target.value as ObligationType)}
          >
            {OBLIGATION_TYPES.map((x) => (
              <option key={x} value={x}>
                {t(OBLIGATION_TYPE_KEYS[x])}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor={ids.description}>
          <span>{t('fields.sponsor_obligation.description.label')}</span>
          <input
            id={ids.description}
            maxLength={500}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </label>
        <label htmlFor={ids.due}>
          <span>{t('fields.sponsor_obligation.due_date.label')}</span>
          <input id={ids.due} type="date" value={due} onChange={(e) => setDue(e.target.value)} />
        </label>
        {error && (
          <span className="company-form__error" role="alert">
            {error}
          </span>
        )}
        <div className="sponsorship__form-actions">
          <button type="submit" className="button button--primary">
            {t('companies.save')}
          </button>
          <button type="button" className="button" onClick={onCancel}>
            {t('companies.cancel')}
          </button>
        </div>
      </fieldset>
    </form>
  );
}

/** "Skapa från paket": the season start the package's deadlines count from. */
function FromPackageDialog({
  defaultStart,
  onSave,
  onCancel,
}: {
  defaultStart: string;
  onSave: (start: string) => Promise<void>;
  onCancel: () => void;
}) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onCancel);
  const { t } = useTranslation();
  const titleId = useId();
  const fieldId = useId();
  const [start, setStart] = useState(defaultStart);
  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId} className="company-dialog__title">
          {t('obligations.fromPackage')}
        </h2>
        <p>{t('obligations.fromPackageHelp')}</p>
        <label htmlFor={fieldId}>{t('obligations.seasonStart')}</label>
        <input id={fieldId} type="date" value={start} onChange={(e) => setStart(e.target.value)} />
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('companies.cancel')}
          </button>
          <button
            type="button"
            className="button button--primary"
            disabled={!start}
            onClick={() => void onSave(start)}
          >
            {t('obligations.create')}
          </button>
        </div>
      </div>
    </div>
  );
}
