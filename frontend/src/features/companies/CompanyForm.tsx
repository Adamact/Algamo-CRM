import { type FormEvent, type ReactNode, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { Company, CompanyValues } from '@/api/companies';
import { candidatesOf, mergeCandidates, useDuplicateCandidates } from '@/api/duplicates';
import { type EntityField, useEntityFields } from '@/api/meta';
import { useAssignableMembers } from '@/api/members';
import type { Tag } from '@/api/tags';
import { MemberPicker } from '@/components/members/MemberPicker';
import type { OwnerInfo } from '@/components/members/OwnerCell';
import i18n from '@/i18n';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { validateOrgNumber } from '@/lib/orgNumber';
import { useFocusInvalidField } from '@/lib/useFocusInvalidField';
import { useSession } from '@/lib/session';
import { usePermission } from '@/org/usePermission';

import { DuplicatePanel } from '@/features/duplicates/DuplicatePanel';

import { TagPicker } from './TagPicker';
import './companies.css';

export interface CompanySubmit {
  values: CompanyValues;
  tags: Tag[];
  confirmPersonalNumber: boolean;
  /** "Skapa ändå" (#42): the duplicate candidates the user saw. */
  acknowledgedDuplicateIds?: string[];
  /** "Skapa och lägg till kontaktperson": go on to the new company's first contact. */
  thenAddContact: boolean;
}

interface CompanyFormProps {
  /** The company being edited; none for "Nytt företag". */
  company?: Company;
  busy: boolean;
  /** The last save's error, shown next to its field. */
  error: unknown;
  onSubmit: (submit: CompanySubmit) => void;
  onCancel: () => void;
  /** "Återställ" for a deleted company with the same organisationsnummer. */
  onRestoreCandidate?: (id: string) => void;
  /** Extra actions in the footer, e.g. "Ta bort". */
  extraActions?: ReactNode;
  /** Leaving the form for a duplicate candidate's page (closes the dialog). */
  onLeave?: () => void;
  /** Offer "Skapa och lägg till kontaktperson" on a new company. */
  offerAddContact?: boolean;
}

type TextField = Exclude<keyof CompanyValues, 'owner_user_id'>;

const EMPTY: CompanyValues = {
  name: '',
  org_number: null,
  domain: null,
  website_url: null,
  industry: null,
  status: null,
  lead_source: null,
  lead_source_detail: null,
  phone: null,
  address_line1: null,
  address_line2: null,
  postal_code: null,
  city: null,
  country: 'SE',
  linkedin_url: null,
  description: null,
  owner_user_id: null,
};

function initialValues(company: Company | undefined): CompanyValues {
  if (!company) return EMPTY;
  return {
    name: company.name,
    org_number: company.org_number_formatted,
    domain: company.domain,
    website_url: company.website_url,
    industry: company.industry,
    status: company.status,
    lead_source: company.lead_source,
    lead_source_detail: company.lead_source_detail,
    phone: company.phone_display ?? company.phone,
    address_line1: company.address_line1,
    address_line2: company.address_line2,
    postal_code: company.postal_code,
    city: company.city,
    country: company.country,
    linkedin_url: company.linkedin_url,
    description: company.description,
    owner_user_id: company.owner_user_id,
  };
}

/**
 * The domain of a website address: `https://www.exempel.test/om` -> `exempel.test`.
 * Nothing for text that is no address ("kommer senare"): its percent-encoded host
 * (`kommer%20senare`) used to land in Domän, where the save was then refused.
 */
export function domainFrom(website: string): string | null {
  const text = website.trim();
  if (!text) return null;
  try {
    const host = new URL(text.includes('://') ? text : `https://${text}`).hostname;
    const domain = host.replace(/^www\./, '').toLowerCase();
    return /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(domain) ? domain : null;
  } catch {
    return null;
  }
}

const ORG_NUMBER_MESSAGES = {
  empty: 'companies.orgNumber.format',
  format: 'companies.orgNumber.format',
  checksum: 'companies.orgNumber.checksum',
} as const;

const FIELD_LABELS = {
  name: 'fields.company.name.label',
  org_number: 'fields.company.org_number.label',
  domain: 'fields.company.domain.label',
  website_url: 'fields.company.website_url.label',
  industry: 'fields.company.industry.label',
  status: 'fields.company.status.label',
  lead_source: 'fields.company.lead_source.label',
  lead_source_detail: 'fields.company.lead_source_detail.label',
  phone: 'fields.company.phone.label',
  address_line1: 'fields.company.address_line1.label',
  address_line2: 'fields.company.address_line2.label',
  postal_code: 'fields.company.postal_code.label',
  city: 'fields.company.city.label',
  country: 'fields.company.country.label',
  linkedin_url: 'fields.company.linkedin_url.label',
  description: 'fields.company.description.label',
  owner_user_id: 'fields.company.owner.label',
} as const;

function isFormField(field: unknown): field is keyof CompanyValues {
  return typeof field === 'string' && Object.hasOwn(FIELD_LABELS, field);
}

/** Where a server error belongs and what it says. */
function serverMessage(error: unknown): { field: keyof CompanyValues | null; text: string } | null {
  if (!(error instanceof ApiError)) return null;
  const field = isFormField(error.details.field) ? error.details.field : null;
  const reason = error.details.reason;
  switch (error.code) {
    case 'invalid_field':
      if (field === 'org_number' && (reason === 'format' || reason === 'checksum')) {
        return { field, text: i18n.t(ORG_NUMBER_MESSAGES[reason]) };
      }
      if (reason === 'required') return { field, text: i18n.t('companies.errors.required') };
      return { field, text: i18n.t('companies.errors.invalid') };
    case 'invalid_option':
      return { field, text: i18n.t('companies.errors.option') };
    case 'owner_not_assignable':
      return { field: 'owner_user_id', text: i18n.t('companies.errors.owner') };
    case 'org_number_taken':
      return { field: 'org_number', text: i18n.t('companies.errors.orgNumberTaken') };
    case 'org_number_deleted':
      return { field: 'org_number', text: i18n.t('companies.errors.orgNumberDeleted') };
    case 'personal_number_needs_confirmation':
      return { field: 'org_number', text: i18n.t('companies.orgNumber.personal') };
    default:
      return { field: null, text: errorMessage(error) };
  }
}

/**
 * Create and edit a company (#34): used by the "Nytt företag" dialog and later by the
 * record page (#39). Läsare see it read-only.
 */
export function CompanyForm({
  company,
  busy,
  error,
  onSubmit,
  onCancel,
  onRestoreCandidate,
  extraActions,
  onLeave,
  offerAddContact = false,
}: CompanyFormProps) {
  const { t } = useTranslation();
  const canEdit = usePermission('records.write');
  const session = useSession();
  const meta = useEntityFields('company');
  const assignable = useAssignableMembers({ enabled: canEdit });
  const ids = useId();
  const [values, setValues] = useState<CompanyValues>(() => ({
    ...initialValues(company),
    owner_user_id: company ? company.owner_user_id : (session.data?.user.id ?? null),
  }));
  const [tags, setTags] = useState<Tag[]>(company?.tags ?? []);
  const [orgNumberMessage, setOrgNumberMessage] = useState<string | null>(null);
  const [personal, setPersonal] = useState(false);
  const [confirmPersonal, setConfirmPersonal] = useState(false);
  // Which button saved last: "Skapa ändå" saves again the same way.
  const thenAddContact = useRef(false);

  // "Möjliga dubbletter" (#42): only while creating.
  const live = useDuplicateCandidates(
    'company',
    {
      name: values.name,
      org_number: values.org_number,
      domain: values.domain,
      website_url: values.website_url,
    },
    !company && canEdit,
  );
  const duplicates = company ? [] : mergeCandidates(candidatesOf(error), live.data);
  const hardDuplicate = duplicates.some((c) => c.strength === 'hard');
  const server = serverMessage(error);
  const formRef = useFocusInvalidField(error);
  const restoreId =
    error instanceof ApiError && error.code === 'org_number_deleted'
      ? String(error.details.restore_candidate_id ?? '')
      : '';
  const needsConfirmation =
    personal || (error instanceof ApiError && error.code === 'personal_number_needs_confirmation');

  function set(field: TextField, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
  }

  function onOrgNumberBlur() {
    const raw = values.org_number ?? '';
    if (!raw.trim()) {
      setOrgNumberMessage(null);
      setPersonal(false);
      return;
    }
    const result = validateOrgNumber(raw);
    if (!result.ok) {
      setOrgNumberMessage(t(ORG_NUMBER_MESSAGES[result.reason]));
      setPersonal(false);
      return;
    }
    setValues((current) => ({ ...current, org_number: result.formatted }));
    setOrgNumberMessage(null);
    setPersonal(result.kind === 'personal_identity_number');
  }

  function onWebsiteBlur() {
    if (!values.domain && values.website_url) {
      const domain = domainFrom(values.website_url);
      if (domain) setValues((current) => ({ ...current, domain }));
    }
  }

  function submit(event: FormEvent<HTMLFormElement> | null, acknowledged?: string[]) {
    event?.preventDefault();
    const cleaned = Object.fromEntries(
      Object.entries(values).map(([key, value]) => [
        key,
        typeof value === 'string' && key !== 'name' && !value.trim() ? null : value,
      ]),
    ) as CompanyValues;
    onSubmit({
      values: cleaned,
      tags,
      confirmPersonalNumber: confirmPersonal,
      acknowledgedDuplicateIds: acknowledged,
      thenAddContact: thenAddContact.current,
    });
  }

  function save(andAddContact: boolean, event: FormEvent<HTMLFormElement> | null = null) {
    thenAddContact.current = andAddContact;
    submit(event);
  }

  const ownerInfo = ((): OwnerInfo | null => {
    const id = values.owner_user_id;
    if (!id) return null;
    if (company?.owner && company.owner.id === id) {
      return {
        id,
        name: company.owner.name,
        active: company.owner.active,
        readOnly: company.owner.read_only,
      };
    }
    const member = assignable.data?.find((m) => m.id === id);
    const name =
      member?.name ?? (id === session.data?.user.id ? session.data.user.display_name : '');
    return { id, name, active: true, readOnly: false };
  })();

  const fieldError = (field: keyof CompanyValues) =>
    server && server.field === field ? server.text : null;

  function text(
    field: TextField,
    options: { type?: string; onBlur?: () => void; required?: boolean } = {},
  ) {
    const id = `${ids}-${field}`;
    const message = fieldError(field) ?? (field === 'org_number' ? orgNumberMessage : null);
    return (
      <div className="company-form__field">
        <label htmlFor={id}>{t(FIELD_LABELS[field])}</label>
        <input
          id={id}
          type={options.type ?? 'text'}
          value={values[field] ?? ''}
          required={options.required}
          aria-invalid={message ? true : undefined}
          aria-describedby={message ? `${id}-error` : undefined}
          onChange={(event) => set(field, event.target.value)}
          onBlur={options.onBlur}
        />
        {message && (
          <span id={`${id}-error`} className="company-form__error">
            {message}
          </span>
        )}
      </div>
    );
  }

  function select(field: 'status' | 'industry' | 'lead_source') {
    const id = `${ids}-${field}`;
    const spec: EntityField | undefined = meta.data?.fields.find((f) => f.name === field);
    const options = (spec?.options ?? []).filter(
      (option) => option.is_active || option.value === values[field],
    );
    const message = fieldError(field);
    return (
      <div className="company-form__field">
        <label htmlFor={id}>{t(FIELD_LABELS[field])}</label>
        <select
          id={id}
          value={values[field] ?? ''}
          aria-invalid={message ? true : undefined}
          onChange={(event) => set(field, event.target.value)}
        >
          {field === 'status' && !company && (
            <option value="">{t('companies.defaultStatus')}</option>
          )}
          {field !== 'status' && <option value="">{t('companies.noValue')}</option>}
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label ?? option.value}
            </option>
          ))}
        </select>
        {message && <span className="company-form__error">{message}</span>}
      </div>
    );
  }

  const readOnly = !canEdit;
  // Built outside the JSX: the field names are code, not texts.
  const inputs = {
    name: text('name', { required: true }),
    orgNumber: text('org_number', { onBlur: onOrgNumberBlur }),
    status: select('status'),
    industry: select('industry'),
    leadSource: select('lead_source'),
    leadSourceDetail: text('lead_source_detail'),
    website: text('website_url', { type: 'url', onBlur: onWebsiteBlur }),
    domain: text('domain'),
    phone: text('phone', { type: 'tel' }),
    linkedin: text('linkedin_url', { type: 'url' }),
    address1: text('address_line1'),
    address2: text('address_line2'),
    postalCode: text('postal_code'),
    city: text('city'),
    country: text('country'),
  };
  const ownerError = fieldError('owner_user_id');
  const saveDisabled =
    busy || !values.name.trim() || (needsConfirmation && !confirmPersonal) || hardDuplicate;

  return (
    <form
      ref={formRef}
      className="company-form"
      onSubmit={(event) => save(false, event)}
      noValidate
    >
      <fieldset disabled={readOnly || busy} className="company-form__grid">
        {inputs.name}
        {inputs.orgNumber}
        {needsConfirmation && (
          <div className="company-form__wide company-form__personal" role="alert">
            <p>{t('companies.orgNumber.personal')}</p>
            <label>
              <input
                type="checkbox"
                checked={confirmPersonal}
                onChange={(event) => setConfirmPersonal(event.target.checked)}
              />{' '}
              {t('companies.orgNumber.confirmPersonal')}
            </label>
          </div>
        )}
        {restoreId && onRestoreCandidate && duplicates.length === 0 && (
          <div className="company-form__wide">
            <button type="button" className="button" onClick={() => onRestoreCandidate(restoreId)}>
              {t('companies.restoreDeleted')}
            </button>
          </div>
        )}
        {inputs.status}
        {inputs.industry}
        {inputs.leadSource}
        {inputs.leadSourceDetail}
        {inputs.website}
        {inputs.domain}
        {inputs.phone}
        {inputs.linkedin}
        {inputs.address1}
        {inputs.address2}
        {inputs.postalCode}
        {inputs.city}
        {inputs.country}
        <div className="company-form__field">
          <span className="company-form__label">{t(FIELD_LABELS.owner_user_id)}</span>
          <MemberPicker
            value={ownerInfo}
            onChange={(id) => setValues((current) => ({ ...current, owner_user_id: id }))}
          />
          {ownerError && <span className="company-form__error">{ownerError}</span>}
        </div>
        <div className="company-form__wide">
          <TagPicker
            label={t('companies.tags')}
            value={tags}
            onChange={setTags}
            disabled={readOnly}
          />
        </div>
        <div className="company-form__field company-form__wide">
          <label htmlFor={`${ids}-description`}>{t(FIELD_LABELS.description)}</label>
          <textarea
            id={`${ids}-description`}
            rows={4}
            value={values.description ?? ''}
            onChange={(event) => set('description', event.target.value)}
          />
        </div>
      </fieldset>
      {duplicates.length > 0 && (
        <DuplicatePanel
          candidates={duplicates}
          busy={busy}
          onLeave={onLeave}
          onCreateAnyway={(ids) => submit(null, ids)}
        />
      )}
      {server && server.field === null && !candidatesOf(error).length && (
        <p className="company-form__error" role="alert">
          {server.text}
        </p>
      )}
      <div className="dialog__actions">
        {extraActions}
        <button type="button" className="button" onClick={onCancel}>
          {readOnly ? t('companies.close') : t('companies.cancel')}
        </button>
        {!readOnly && !company && offerAddContact && (
          <button
            type="button"
            className="button"
            disabled={saveDisabled}
            onClick={() => save(true)}
          >
            {t('companies.createAndAddContact')}
          </button>
        )}
        {!readOnly && (
          <button type="submit" className="button button--primary" disabled={saveDisabled}>
            {company ? t('companies.save') : t('companies.create')}
          </button>
        )}
      </div>
    </form>
  );
}
