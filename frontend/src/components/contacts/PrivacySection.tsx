import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useRefreshRecord } from '@/api/patchRecord';
import {
  type ContactPrivacyChanges,
  DATA_SOURCES,
  type DataSource,
  LEGAL_BASES,
  type LegalBasis,
  saveContactPrivacy,
} from '@/api/privacy';
import type { RecordRow } from '@/api/records';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import './privacy.css';

const BASIS_LABELS = {
  legitimate_interest: 'fields.person.legal_basis.legitimate_interest',
  contract: 'fields.person.legal_basis.contract',
  consent: 'fields.person.legal_basis.consent',
  legal_obligation: 'fields.person.legal_basis.legal_obligation',
  other: 'fields.person.legal_basis.other',
} as const satisfies Record<LegalBasis, string>;

const SOURCE_LABELS = {
  manual: 'fields.person.data_source.manual',
  import: 'fields.person.data_source.import',
  email: 'fields.person.data_source.email',
  web_form: 'fields.person.data_source.web_form',
  referral: 'fields.person.data_source.referral',
  event: 'fields.person.data_source.event',
  other: 'fields.person.data_source.other',
} as const satisfies Record<DataSource, string>;

function day(value: unknown): string {
  return typeof value === 'string' && value ? value.slice(0, 10) : '';
}

interface PrivacySectionProps {
  record: RecordRow;
  readOnly: boolean;
}

/**
 * "Integritet" on a contact's record page (#111): legal basis, data source, "Informerad
 * om behandlingen" and the "Kontakta inte" toggle. Any member sets "Kontakta inte"; only
 * an admin clears it, with a note.
 */
export function PrivacySection({ record, readOnly }: PrivacySectionProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshRecord('person');
  const isAdmin = usePermission('org.settings.update');
  const ids = useId();
  const [busy, setBusy] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [note, setNote] = useState('');
  const blocked = record.do_not_contact === true;

  async function save(changes: ContactPrivacyChanges): Promise<boolean> {
    setBusy(true);
    try {
      await saveContactPrivacy(organization.slug, record.id, changes);
      await refresh(record.id);
      return true;
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
      return false;
    } finally {
      setBusy(false);
    }
  }

  const disabled = readOnly || busy;

  return (
    <section className="record-page__group privacy-section" aria-labelledby={`${ids}-title`}>
      <h2 id={`${ids}-title`}>{t('privacy.section')}</h2>

      <div className={`privacy-section__toggle${blocked ? ' privacy-section__toggle--on' : ''}`}>
        <label>
          <input
            type="checkbox"
            checked={blocked}
            disabled={disabled || (blocked && !isAdmin)}
            onChange={(event) => {
              if (event.target.checked) void save({ do_not_contact: true });
              else setClearing(true);
            }}
          />{' '}
          <strong>{t('fields.person.do_not_contact.label')}</strong>
        </label>
        {blocked && (
          <span className="privacy-section__muted">
            {t('privacy.objectedOn', { date: day(record.objected_at) })}
            {!isAdmin && ` ${t('privacy.onlyAdminClears')}`}
          </span>
        )}
        {typeof record.objection_note === 'string' && record.objection_note && (
          <span className="privacy-section__muted">{record.objection_note}</span>
        )}
        {clearing && (
          <form
            className="privacy-section__field"
            onSubmit={(event) => {
              event.preventDefault();
              void save({ do_not_contact: false, objection_note: note.trim() }).then((ok) => {
                if (ok) {
                  setClearing(false);
                  setNote('');
                }
              });
            }}
          >
            <label htmlFor={`${ids}-note`}>{t('privacy.clearReason')}</label>
            <textarea
              id={`${ids}-note`}
              rows={2}
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
            <span>
              <button type="submit" className="button" disabled={busy || !note.trim()}>
                {t('privacy.clear')}
              </button>{' '}
              <button type="button" className="button" onClick={() => setClearing(false)}>
                {t('privacy.cancel')}
              </button>
            </span>
          </form>
        )}
      </div>

      <div className="privacy-section__field">
        <label htmlFor={`${ids}-basis`}>{t('fields.person.legal_basis.label')}</label>
        <select
          id={`${ids}-basis`}
          value={String(record.legal_basis ?? 'legitimate_interest')}
          disabled={disabled}
          onChange={(event) => void save({ legal_basis: event.target.value as LegalBasis })}
        >
          {LEGAL_BASES.map((basis) => (
            <option key={basis} value={basis}>
              {t(BASIS_LABELS[basis])}
            </option>
          ))}
        </select>
      </div>
      <TextField
        id={`${ids}-basis-note`}
        label={t('fields.person.legal_basis_note.label')}
        value={record.legal_basis_note}
        disabled={disabled}
        onSave={(value) => void save({ legal_basis_note: value })}
      />

      <div className="privacy-section__field">
        <label htmlFor={`${ids}-source`}>{t('fields.person.data_source.label')}</label>
        <select
          id={`${ids}-source`}
          value={String(record.data_source ?? 'manual')}
          disabled={disabled}
          onChange={(event) => void save({ data_source: event.target.value as DataSource })}
        >
          {DATA_SOURCES.map((source) => (
            <option key={source} value={source}>
              {t(SOURCE_LABELS[source])}
            </option>
          ))}
        </select>
      </div>
      <TextField
        id={`${ids}-source-detail`}
        label={t('fields.person.data_source_detail.label')}
        value={record.data_source_detail}
        disabled={disabled}
        onSave={(value) => void save({ data_source_detail: value })}
      />

      <div className="privacy-section__field">
        <label htmlFor={`${ids}-informed`}>
          {t('fields.person.privacy_info_provided_at.label')}
        </label>
        <input
          id={`${ids}-informed`}
          type="date"
          value={day(record.privacy_info_provided_at)}
          disabled={disabled}
          onChange={(event) => void save({ privacy_info_provided_at: event.target.value || null })}
        />
        {!record.privacy_info_provided_at && !readOnly && (
          <button
            type="button"
            className="button button--small"
            disabled={disabled}
            onClick={() => void save({ privacy_info_provided_at: new Date().toISOString() })}
          >
            {t('privacy.markInformed')}
          </button>
        )}
      </div>
      <p className="privacy-section__muted">
        {t('privacy.collectedOn', { date: day(record.collected_at) })}
      </p>
    </section>
  );
}

function TextField({
  id,
  label,
  value,
  disabled,
  onSave,
}: {
  id: string;
  label: string;
  value: unknown;
  disabled: boolean;
  onSave: (value: string | null) => void;
}) {
  const stored = typeof value === 'string' ? value : '';
  const [draft, setDraft] = useState(stored);
  const [shown, setShown] = useState(stored);
  if (shown !== stored) {
    setShown(stored);
    setDraft(stored);
  }
  return (
    <div className="privacy-section__field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        value={draft}
        disabled={disabled}
        maxLength={500}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => {
          if (draft.trim() !== stored) onSave(draft.trim() || null);
        }}
      />
    </div>
  );
}
