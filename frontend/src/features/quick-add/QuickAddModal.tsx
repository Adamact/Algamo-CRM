import { useQueryClient } from '@tanstack/react-query';
import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';

import { candidatesOf } from '@/api/duplicates';
import {
  parseQuickAdd,
  type QuickCompany,
  type QuickContact,
  type QuickParse,
  saveQuickAdd,
} from '@/api/quickAdd';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';
import { useFocusTrap } from '@/lib/useFocusTrap';

import { nameFromSlug, normalizeLinkedIn, splitName } from './linkedinSlug';
import './quick-add.css';
import '@/components/records/records.css';

type Tab = 'signature' | 'linkedin';
const TABS: Tab[] = ['signature', 'linkedin'];
type CompanyMode = 'existing' | 'new' | 'none';

const CONTACT_FIELDS = {
  first_name: 'fields.person.first_name.label',
  last_name: 'fields.person.last_name.label',
  job_title: 'fields.person.job_title.label',
  email: 'quickAdd.email',
  phone: 'fields.person.phone.label',
  mobile_phone: 'fields.person.mobile_phone.label',
  linkedin_url: 'fields.person.linkedin_url.label',
} as const satisfies Record<keyof QuickContact, string>;

const COMPANY_FIELDS = {
  name: 'fields.company.name.label',
  org_number: 'fields.company.org_number.label',
  domain: 'fields.company.domain.label',
} as const;

interface QuickAddModalProps {
  /** "Lägg till kontaktperson › Från signatur" on a company page. */
  company?: { id: string; name: string };
  onClose: () => void;
}

/**
 * "Snabbregistrera kontakt" (#65): paste a signature or a LinkedIn link, check the
 * prefilled contact (and company), save. The text is parsed by the CRM's own API and kept
 * only when "Spara signaturen som anteckning" is ticked; the LinkedIn link is never
 * fetched.
 */
export function QuickAddModal({ company, onClose }: QuickAddModalProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const titleId = useId();
  const ids = useId();
  const [tab, setTab] = useState<Tab>('signature');
  const [text, setText] = useState('');
  const [link, setLink] = useState('');
  const [parsed, setParsed] = useState<QuickParse | null>(null);
  const [contact, setContact] = useState<QuickContact>({});
  const [companyValues, setCompanyValues] = useState<QuickCompany>({});
  const [mode, setMode] = useState<CompanyMode>(company ? 'existing' : 'none');
  const [updateExisting, setUpdateExisting] = useState(false);
  const [saveNote, setSaveNote] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Escape closes, focus back on close (#286).
  useFocusTrap(dialogPanel, true, onClose);

  function apply(result: QuickParse, extra: QuickContact = {}) {
    setParsed(result);
    setContact({ ...result.contact, ...extra });
    setCompanyValues(result.company);
    setUpdateExisting(false);
    if (!company) {
      setMode(result.company_match ? 'existing' : result.company.name ? 'new' : 'none');
    }
  }

  async function run(source: string, extra: QuickContact = {}) {
    setBusy(true);
    setError(null);
    try {
      apply(await parseQuickAdd(organization.slug, source), extra);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function readLink() {
    const found = normalizeLinkedIn(link);
    if (!found) {
      setError(new ApiError(422, 'quick_add_linkedin', null));
      return;
    }
    // Only the normalized URL goes to the API (for "Finns redan"); nothing is fetched.
    const name = found.kind === 'person' ? splitName(nameFromSlug(found.slug)) : null;
    void run(
      found.url,
      found.kind === 'person' && name
        ? { linkedin_url: found.url, first_name: name.first, last_name: name.last }
        : {},
    );
  }

  async function save(acknowledged: string[] = []) {
    if (!parsed) return;
    setBusy(true);
    setError(null);
    try {
      const companyId = company?.id ?? parsed.company_match?.id ?? null;
      const { person } = await saveQuickAdd(organization.slug, {
        contact,
        company_mode: mode,
        company_id: mode === 'existing' ? companyId : null,
        company: mode === 'new' ? companyValues : undefined,
        update_person_id: updateExisting ? (parsed.existing_person?.id ?? null) : null,
        save_note: tab === 'signature' && saveNote,
        text: tab === 'signature' && saveNote ? text : undefined,
        acknowledged_duplicate_ids: acknowledged,
      });
      await Promise.all(
        ['people', 'records', 'companies'].map((key) =>
          queryClient.invalidateQueries({ queryKey: ['org', organization.slug, key] }),
        ),
      );
      onClose();
      void navigate(orgPath(organization.slug, `/people/${person.id}`));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const check = new Set(parsed?.check ?? []);
  const existing = parsed?.existing_person ?? null;
  const duplicates = candidatesOf(error);
  const blocked = Boolean(existing) && !updateExisting;
  const companyName = company?.name ?? parsed?.company_match?.name ?? null;

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog quick-add"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId}>{t('quickAdd.title')}</h2>
        <div className="quick-add__tabs" role="tablist">
          {TABS.map((value) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={tab === value}
              onClick={() => {
                setTab(value);
                setParsed(null);
                setError(null);
              }}
            >
              {value === 'signature' ? t('quickAdd.tabSignature') : t('quickAdd.tabLinkedIn')}
            </button>
          ))}
        </div>

        {tab === 'signature' ? (
          <div className="quick-add__field">
            <label htmlFor={`${ids}-text`}>{t('quickAdd.pasteSignature')}</label>
            <textarea
              id={`${ids}-text`}
              rows={7}
              maxLength={20_000}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
            <button
              type="button"
              className="button"
              disabled={busy || !text.trim()}
              onClick={() => void run(text)}
            >
              {t('quickAdd.read')}
            </button>
          </div>
        ) : (
          <div className="quick-add__field">
            <label htmlFor={`${ids}-link`}>{t('quickAdd.pasteLinkedIn')}</label>
            <input
              id={`${ids}-link`}
              type="url"
              value={link}
              onChange={(event) => setLink(event.target.value)}
            />
            <span className="quick-add__muted">{t('quickAdd.neverFetched')}</span>
            <button
              type="button"
              className="button"
              disabled={busy || !link.trim()}
              onClick={readLink}
            >
              {t('quickAdd.read')}
            </button>
          </div>
        )}

        {parsed && (
          <form
            className="quick-add__result"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            {existing && (
              <div className="quick-add__existing" role="status">
                <span>{t('quickAdd.exists', { name: existing.name })}</span>{' '}
                <Link to={orgPath(organization.slug, `/people/${existing.id}`)} onClick={onClose}>
                  {t('quickAdd.open')}
                </Link>
                <label>
                  <input
                    type="checkbox"
                    checked={updateExisting}
                    onChange={(event) => setUpdateExisting(event.target.checked)}
                  />{' '}
                  {t('quickAdd.updateExisting')}
                </label>
              </div>
            )}
            <fieldset className="quick-add__grid">
              <legend>{t('quickAdd.contact')}</legend>
              {(Object.keys(CONTACT_FIELDS) as (keyof QuickContact)[]).map((name) => (
                <div key={name} className="quick-add__field">
                  <label htmlFor={`${ids}-${name}`}>
                    {t(CONTACT_FIELDS[name])}
                    {check.has(`contact.${name}`) && (
                      <span className="quick-add__check"> {t('quickAdd.check')}</span>
                    )}
                  </label>
                  <input
                    id={`${ids}-${name}`}
                    value={contact[name] ?? ''}
                    onChange={(event) =>
                      setContact((current) => ({ ...current, [name]: event.target.value }))
                    }
                  />
                </div>
              ))}
            </fieldset>

            <fieldset className="quick-add__company">
              <legend>{t('quickAdd.company')}</legend>
              {companyName && (
                <label>
                  <input
                    type="radio"
                    name={`${ids}-mode`}
                    checked={mode === 'existing'}
                    onChange={() => setMode('existing')}
                  />{' '}
                  {t('quickAdd.linkExisting', { name: companyName })}
                </label>
              )}
              {!company && (
                <label>
                  <input
                    type="radio"
                    name={`${ids}-mode`}
                    checked={mode === 'new'}
                    onChange={() => setMode('new')}
                  />{' '}
                  {t('quickAdd.createNew', { name: companyValues.name ?? '' })}
                </label>
              )}
              <label>
                <input
                  type="radio"
                  name={`${ids}-mode`}
                  checked={mode === 'none'}
                  onChange={() => setMode('none')}
                />{' '}
                {t('quickAdd.noCompany')}
              </label>
              {mode === 'new' &&
                (Object.keys(COMPANY_FIELDS) as (keyof typeof COMPANY_FIELDS)[]).map((name) => (
                  <div key={name} className="quick-add__field">
                    <label htmlFor={`${ids}-company-${name}`}>
                      {t(COMPANY_FIELDS[name])}
                      {check.has(`company.${name}`) && (
                        <span className="quick-add__check"> {t('quickAdd.check')}</span>
                      )}
                    </label>
                    <input
                      id={`${ids}-company-${name}`}
                      value={companyValues[name] ?? ''}
                      onChange={(event) =>
                        setCompanyValues((current) => ({ ...current, [name]: event.target.value }))
                      }
                    />
                  </div>
                ))}
            </fieldset>

            {tab === 'signature' && (
              <label>
                <input
                  type="checkbox"
                  checked={saveNote}
                  onChange={(event) => setSaveNote(event.target.checked)}
                />{' '}
                {t('quickAdd.saveNote')}
              </label>
            )}

            {duplicates.length > 0 && (
              <div className="quick-add__existing" role="alert">
                <span>{t('quickAdd.likelyDuplicates')}</span>
                <ul>
                  {duplicates.map((c) => (
                    <li key={c.id}>{c.name}</li>
                  ))}
                </ul>
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => void save(duplicates.map((c) => c.id))}
                >
                  {t('duplicates.createAnyway')}
                </button>
              </div>
            )}
            <div className="dialog__actions">
              <button type="button" className="button" onClick={onClose}>
                {t('quickAdd.cancel')}
              </button>
              <button type="submit" className="button button--primary" disabled={busy || blocked}>
                {updateExisting ? t('quickAdd.update') : t('quickAdd.save')}
              </button>
            </div>
          </form>
        )}
        {error !== null && duplicates.length === 0 && (
          <p className="quick-add__error" role="alert">
            {error instanceof ApiError ? errorMessage(error) : t('errors.generic')}
          </p>
        )}
        {!parsed && (
          <div className="dialog__actions">
            <button type="button" className="button" onClick={onClose}>
              {t('quickAdd.cancel')}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
