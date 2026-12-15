import { type FormEvent, type ReactNode, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useAssignableMembers } from '@/api/members';
import { useEntityFields } from '@/api/meta';
import type { EmailDraft, Person, PersonCompany, PersonValues } from '@/api/people';
import { candidatesOf, mergeCandidates, useDuplicateCandidates } from '@/api/duplicates';
import type { Tag } from '@/api/tags';
import { MemberPicker } from '@/components/members/MemberPicker';
import type { OwnerInfo } from '@/components/members/OwnerCell';
import { TagPicker } from '@/features/companies/TagPicker';
import i18n from '@/i18n';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useSession } from '@/lib/session';
import { useFocusInvalidField } from '@/lib/useFocusInvalidField';
import { usePermission } from '@/org/usePermission';

import { CompanyCombobox } from './CompanyCombobox';
import { DuplicatePanel } from '@/features/duplicates/DuplicatePanel';

import { EmailListEditor, type EmailListHandle } from './EmailListEditor';
import { LiftSuppression } from './LiftSuppression';
import '@/features/companies/companies.css';
import './people.css';

export interface PersonSubmit {
  values: PersonValues;
  emails: EmailDraft[];
  tags: Tag[];
  /** "Skapa ändå" (#42): the duplicate candidates the user saw. */
  acknowledgedDuplicateIds?: string[];
  /** "Skapa och skriv e-post": go on to the compose dialog for the new contact. */
  thenCompose: boolean;
}

interface PersonFormProps {
  person?: Person;
  /** Prefill for "Ny kontaktperson" on a company page (#39). */
  prefill?: { company?: PersonCompany };
  busy: boolean;
  error: unknown;
  onSubmit: (submit: PersonSubmit) => void;
  onCancel: () => void;
  /** "Återställ" for a deleted person with the same e-mail address. */
  onRestoreCandidate?: (id: string) => void;
  extraActions?: ReactNode;
  /** Leaving the form for a duplicate candidate's page (closes the dialog). */
  onLeave?: () => void;
  /**
   * "Skapa och skriv e-post" on a new contact: `offer` next to "Skapa kontaktperson",
   * `only` when the form was opened to write to the new contact.
   */
  compose?: 'offer' | 'only';
}

type TextField =
  'first_name' | 'last_name' | 'job_title' | 'phone' | 'mobile_phone' | 'linkedin_url';

const LABELS = {
  first_name: 'fields.person.first_name.label',
  last_name: 'fields.person.last_name.label',
  job_title: 'fields.person.job_title.label',
  phone: 'fields.person.phone.label',
  mobile_phone: 'fields.person.mobile_phone.label',
  linkedin_url: 'fields.person.linkedin_url.label',
  company_id: 'fields.person.company.label',
  outreach_status: 'fields.person.outreach_status.label',
  owner_user_id: 'fields.person.owner.label',
  preferred_language: 'fields.person.preferred_language.label',
  description: 'fields.person.description.label',
} as const;

function isLabelled(field: unknown): field is keyof typeof LABELS {
  return typeof field === 'string' && Object.hasOwn(LABELS, field);
}

/** Where a server error belongs and what it says. */
function serverMessage(error: unknown): { field: string | null; text: string } | null {
  if (!(error instanceof ApiError)) return null;
  const field = typeof error.details.field === 'string' ? error.details.field : null;
  switch (error.code) {
    case 'invalid_field':
      if (field === 'email') return { field: 'email', text: i18n.t('people.invalidEmail') };
      return {
        field: isLabelled(field) ? field : null,
        text: i18n.t('companies.errors.invalid'),
      };
    case 'invalid_option':
      return { field, text: i18n.t('companies.errors.option') };
    case 'owner_not_assignable':
      return { field: 'owner_user_id', text: i18n.t('companies.errors.owner') };
    case 'person_needs_name_or_email':
      return { field: null, text: i18n.t('people.needsNameOrEmail') };
    case 'email_taken':
      return { field: 'email', text: i18n.t('people.emailTaken') };
    case 'email_taken_deleted':
      return { field: 'email', text: i18n.t('people.emailTakenDeleted') };
    case 'email_suppressed':
      return { field: 'email', text: i18n.t('people.emailSuppressed') };
    default:
      return { field: null, text: errorMessage(error) };
  }
}

function initial(person: Person | undefined, prefill: PersonFormProps['prefill']): PersonValues {
  return {
    first_name: person?.first_name ?? null,
    last_name: person?.last_name ?? null,
    job_title: person?.job_title ?? null,
    company_id: person?.company_id ?? prefill?.company?.id ?? null,
    linkedin_url: person?.linkedin_url ?? null,
    phone: person?.phone ?? null,
    mobile_phone: person?.mobile_phone ?? null,
    outreach_status: person?.outreach_status ?? null,
    preferred_language: person?.preferred_language ?? 'sv',
    description: person?.description ?? null,
    owner_user_id: person?.owner_user_id ?? null,
  };
}

/** Create and edit a contact person (#36). Läsare see it read-only. Nothing here sends e-mail. */
export function PersonForm({
  person,
  prefill,
  busy,
  error,
  onSubmit,
  onCancel,
  onRestoreCandidate,
  extraActions,
  onLeave,
  compose,
}: PersonFormProps) {
  const { t } = useTranslation();
  const canEdit = usePermission('records.write');
  const session = useSession();
  const meta = useEntityFields('person');
  const assignable = useAssignableMembers({ enabled: canEdit });
  const ids = useId();
  const [values, setValues] = useState<PersonValues>(() => ({
    ...initial(person, prefill),
    owner_user_id: person ? person.owner_user_id : (session.data?.user.id ?? null),
  }));
  const [company, setCompany] = useState<PersonCompany | null>(
    person?.company ?? prefill?.company ?? null,
  );
  const [emails, setEmails] = useState<EmailDraft[]>(person?.emails ?? []);
  // The address typed in "Ny e-postadress" but not added yet (#350).
  const [pendingEmail, setPendingEmail] = useState<string | null>(null);
  const emailEditor = useRef<EmailListHandle>(null);
  const [tags, setTags] = useState<Tag[]>(person?.tags ?? []);
  // Which button saved last: "Skapa ändå" and a lifted suppression save again the same way.
  const thenCompose = useRef(compose === 'only');
  const [emailNeeded, setEmailNeeded] = useState(false);

  // "Möjliga dubbletter" (#42): only while creating.
  const live = useDuplicateCandidates(
    'person',
    {
      first_name: values.first_name,
      last_name: values.last_name,
      email: [...emails.map((e) => e.email), ...(pendingEmail ? [pendingEmail] : [])],
      mobile_phone: values.mobile_phone,
      phone: values.phone,
      company_id: company?.id,
    },
    !person && canEdit,
  );
  const duplicates = person ? [] : mergeCandidates(candidatesOf(error), live.data);
  const hardDuplicate = duplicates.some((c) => c.strength === 'hard');
  const server = serverMessage(error);
  const formRef = useFocusInvalidField(error);
  const restoreId =
    error instanceof ApiError && error.code === 'email_taken_deleted'
      ? String(error.details.restore_candidate_id ?? '')
      : '';
  const suppressedEmail =
    error instanceof ApiError &&
    error.code === 'email_suppressed' &&
    typeof error.details.email === 'string'
      ? error.details.email
      : '';
  const readOnly = !canEdit;
  const fieldError = (field: string) => (server && server.field === field ? server.text : null);

  function set(field: keyof PersonValues, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
  }

  function submit(event: FormEvent<HTMLFormElement> | null, acknowledged?: string[]) {
    event?.preventDefault();
    // Saving takes the address still in the input along, in the same click (#350).
    const allEmails = emailEditor.current ? emailEditor.current.commitPending() : emails;
    if (!allEmails) return;
    // An email needs an address to go to: ask for it here, not in the compose dialog.
    const noAddress = thenCompose.current && allEmails.length === 0;
    setEmailNeeded(noAddress);
    if (noAddress) {
      emailEditor.current?.focus();
      return;
    }
    const cleaned = Object.fromEntries(
      Object.entries(values).map(([key, value]) => [
        key,
        typeof value === 'string' && !value.trim() ? null : value,
      ]),
    ) as PersonValues;
    onSubmit({
      values: { ...cleaned, company_id: company?.id ?? null },
      emails: allEmails,
      tags,
      acknowledgedDuplicateIds: acknowledged,
      thenCompose: thenCompose.current,
    });
  }

  function save(andCompose: boolean, event: FormEvent<HTMLFormElement> | null = null) {
    thenCompose.current = andCompose;
    submit(event);
  }

  function text(field: TextField, type = 'text') {
    const id = `${ids}-${field}`;
    const message = fieldError(field);
    return (
      <div className="company-form__field">
        <label htmlFor={id}>{t(LABELS[field])}</label>
        <input
          id={id}
          type={type}
          value={values[field] ?? ''}
          aria-invalid={message ? true : undefined}
          onChange={(event) => set(field, event.target.value)}
        />
        {message && <span className="company-form__error">{message}</span>}
      </div>
    );
  }

  const statusSpec = meta.data?.fields.find((f) => f.name === 'outreach_status');
  const statusOptions = (statusSpec?.options ?? []).filter(
    (o) => o.is_active || o.value === values.outreach_status,
  );
  const ownerInfo = ((): OwnerInfo | null => {
    const id = values.owner_user_id;
    if (!id) return null;
    if (person?.owner && person.owner.id === id) {
      return {
        id,
        name: person.owner.name,
        active: person.owner.active,
        readOnly: person.owner.read_only,
      };
    }
    const member = assignable.data?.find((m) => m.id === id);
    const name =
      member?.name ?? (id === session.data?.user.id ? session.data.user.display_name : '');
    return { id, name, active: true, readOnly: false };
  })();

  // Built outside the JSX: the field names are code, not texts.
  const inputs = {
    firstName: text('first_name'),
    lastName: text('last_name'),
    jobTitle: text('job_title'),
    phone: text('phone', 'tel'),
    mobile: text('mobile_phone', 'tel'),
    linkedin: text('linkedin_url', 'url'),
  };
  const ownerError = fieldError('owner_user_id');
  // Asked for until there is an address: one in the list, or a valid one being typed.
  const emailError =
    fieldError('email') ??
    (emailNeeded && emails.length === 0 && !pendingEmail ? t('people.emailNeededToCompose') : null);
  const statusId = `${ids}-status`;
  const languageId = `${ids}-language`;
  const descriptionId = `${ids}-description`;

  return (
    <form
      ref={formRef}
      className="company-form"
      onSubmit={(event) => save(compose === 'only', event)}
      noValidate
    >
      <fieldset disabled={readOnly || busy} className="company-form__grid">
        {inputs.firstName}
        {inputs.lastName}
        {inputs.jobTitle}
        <CompanyCombobox
          label={t(LABELS.company_id)}
          value={company}
          onChange={setCompany}
          disabled={readOnly}
        />
        <EmailListEditor
          ref={emailEditor}
          value={emails}
          onChange={setEmails}
          onPendingChange={setPendingEmail}
          disabled={readOnly}
          error={emailError}
        />
        {suppressedEmail && !readOnly && (
          <LiftSuppression email={suppressedEmail} onLifted={() => submit(null)} />
        )}
        {restoreId && onRestoreCandidate && duplicates.length === 0 && (
          <div className="company-form__wide">
            <button type="button" className="button" onClick={() => onRestoreCandidate(restoreId)}>
              {t('people.restoreDeleted')}
            </button>
          </div>
        )}
        {inputs.phone}
        {inputs.mobile}
        {inputs.linkedin}
        <div className="company-form__field">
          <label htmlFor={statusId}>{t(LABELS.outreach_status)}</label>
          <select
            id={statusId}
            value={values.outreach_status ?? ''}
            onChange={(event) => set('outreach_status', event.target.value)}
          >
            {!person && <option value="">{t('companies.defaultStatus')}</option>}
            {statusOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label ?? option.value}
              </option>
            ))}
          </select>
        </div>
        <div className="company-form__field">
          <span className="company-form__label">{t(LABELS.owner_user_id)}</span>
          <MemberPicker
            value={ownerInfo}
            onChange={(id) => setValues((current) => ({ ...current, owner_user_id: id }))}
          />
          {ownerError && <span className="company-form__error">{ownerError}</span>}
        </div>
        <div className="company-form__field">
          <label htmlFor={languageId}>{t(LABELS.preferred_language)}</label>
          <select
            id={languageId}
            value={values.preferred_language}
            onChange={(event) => set('preferred_language', event.target.value)}
          >
            <option value="sv">{t('fields.person.preferred_language.sv')}</option>
            <option value="en">{t('fields.person.preferred_language.en')}</option>
          </select>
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
          <label htmlFor={descriptionId}>{t(LABELS.description)}</label>
          <textarea
            id={descriptionId}
            rows={3}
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
        {!readOnly && !person && compose === 'offer' && (
          <button
            type="button"
            className="button"
            disabled={busy || hardDuplicate}
            onClick={() => save(true)}
          >
            {t('people.createAndCompose')}
          </button>
        )}
        {!readOnly && (
          <button type="submit" className="button button--primary" disabled={busy || hardDuplicate}>
            {person
              ? t('companies.save')
              : compose === 'only'
                ? t('people.createAndCompose')
                : t('people.create')}
          </button>
        )}
      </div>
    </form>
  );
}
