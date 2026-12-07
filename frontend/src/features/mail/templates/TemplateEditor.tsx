import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useBlocker } from 'react-router';

import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { useToast } from '@/components/toast/Toast';
import {
  ATTEMPT_NUMBERS,
  createTemplate,
  type EmailTemplate,
  LANGUAGES,
  type NewTemplateValues,
  PURPOSES,
  saveTemplate,
  type TemplatePreviewData,
  type TemplateValues,
  type UnknownVariable,
  useTemplateVariables,
} from '@/features/mail/templates/api';
import { TemplatePreview } from '@/features/mail/templates/TemplatePreview';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

type Field = 'subject' | 'body';
const SUBJECT: Field = 'subject';
const BODY: Field = 'body';

const EMPTY: TemplateValues = {
  name: '',
  purpose: 'outreach',
  attempt_number: null,
  language: 'sv',
  subject: '',
  body: '',
  is_default: false,
};

function valuesOf(template: EmailTemplate | null): TemplateValues {
  if (!template) return EMPTY;
  const { name, purpose, attempt_number, language, subject, body, is_default } = template;
  return { name, purpose, attempt_number, language, subject, body, is_default };
}

/** A new template sends `attempt_number` only where it means something (follow-ups). */
function createValues(values: TemplateValues): NewTemplateValues {
  return values.purpose === 'follow_up' ? values : { ...values, attempt_number: undefined };
}

interface TemplateEditorProps {
  /** Null for **Ny mall**. */
  template: EmailTemplate | null;
  /** The organization's live templates, for the default-replacement question. */
  templates: EmailTemplate[];
  canEdit: boolean;
  onSaved: (template: EmailTemplate) => void;
  onClose: () => void;
}

/**
 * The template editor (#73): fields, **Infoga variabel** at the cursor, the default
 * toggle, a live server-side preview and the Historik tab. A save carries
 * `expected_updated_at`; if someone else saved first the user's text stays in the editor.
 */
export function TemplateEditor({
  template,
  templates,
  canEdit,
  onSaved,
  onClose,
}: TemplateEditorProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const variables = useTemplateVariables();
  const [start, setStart] = useState<TemplateValues>(() => valuesOf(template));
  const [form, setForm] = useState<TemplateValues>(() => valuesOf(template));
  const [tab, setTab] = useState<'edit' | 'history'>('edit');
  const [saving, setSaving] = useState(false);
  const [unknown, setUnknown] = useState<UnknownVariable[]>([]);
  const [conflict, setConflict] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [replacing, setReplacing] = useState<EmailTemplate | null>(null);
  const lastField = useRef<Field>('body');
  const subjectRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const [savedTemplate, setSavedTemplate] = useState<EmailTemplate | null>(null);
  const ids = {
    name: useId(),
    purpose: useId(),
    attempt: useId(),
    language: useId(),
    subject: useId(),
    body: useId(),
    variable: useId(),
  };

  const dirty = (Object.keys(form) as (keyof TemplateValues)[]).some(
    (key) => form[key] !== start[key],
  );
  // Leaving with unsaved changes asks first ("Lämna utan att spara?").
  const blocker = useBlocker(dirty && !saving);
  useEffect(() => {
    if (blocker.state !== 'blocked') return;
    if (window.confirm(t('mail.templates.editor.leaveConfirm'))) blocker.proceed();
    else blocker.reset();
  }, [blocker, t]);

  // After a save has rendered (no longer dirty), so the navigation is not blocked.
  const reported = useRef<EmailTemplate | null>(null);
  useEffect(() => {
    if (!savedTemplate || reported.current === savedTemplate) return;
    reported.current = savedTemplate;
    onSaved(savedTemplate);
  }, [savedTemplate, onSaved]);

  const onPreview = useCallback((preview: TemplatePreviewData | null) => {
    setUnknown(preview?.unknown ?? []);
  }, []);

  function set<K extends keyof TemplateValues>(key: K, value: TemplateValues[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  /** Only a follow-up template is for one attempt (#92); any other is for none. */
  function choosePurpose(purpose: TemplateValues['purpose']) {
    setForm((current) => ({
      ...current,
      purpose,
      attempt_number: purpose === 'follow_up' ? current.attempt_number : null,
    }));
  }

  function insertVariable(key: string) {
    if (!key) return;
    const field = lastField.current;
    const element = field === 'subject' ? subjectRef.current : bodyRef.current;
    const text = form[field];
    const token = `{${key}}`;
    const from = element?.selectionStart ?? text.length;
    const to = element?.selectionEnd ?? from;
    set(field, text.slice(0, from) + token + text.slice(to));
    window.requestAnimationFrame(() => {
      element?.focus();
      element?.setSelectionRange(from + token.length, from + token.length);
    });
  }

  function otherDefault(values: TemplateValues): EmailTemplate | undefined {
    return templates.find(
      (other) =>
        other.id !== template?.id &&
        other.is_default &&
        other.purpose === values.purpose &&
        other.language === values.language &&
        other.attempt_number === values.attempt_number,
    );
  }

  function toggleDefault(on: boolean) {
    const current = on ? otherDefault(form) : undefined;
    if (current) setReplacing(current);
    else set('is_default', on);
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canEdit || unknown.length > 0) return;
    setSaving(true);
    setError(null);
    setConflict(null);
    try {
      const saved = template
        ? await saveTemplate(
            organization.slug,
            template.id,
            Object.fromEntries(
              (Object.keys(form) as (keyof TemplateValues)[])
                .filter((key) => form[key] !== start[key])
                .map((key) => [key, form[key]]),
            ),
            template.updated_at,
          )
        : await createTemplate(organization.slug, createValues(form));
      setStart(valuesOf(saved.template));
      setForm(valuesOf(saved.template));
      toast({ message: t('mail.templates.editor.saved') });
      setSavedTemplate(saved.template);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'stale_write') {
        // The user's text stays; they decide when to reload.
        setConflict(String(caught.details.updated_by_name ?? t('mail.templates.editor.someone')));
      } else if (caught instanceof ApiError && caught.code === 'unknown_variable') {
        setUnknown((caught.details.unknown as UnknownVariable[] | undefined) ?? []);
      } else {
        setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      }
    } finally {
      setSaving(false);
    }
  }

  function unknownMessages(part: Field) {
    return unknown
      .filter((u) => u.part === part)
      .map((u) => (
        <p key={`${u.part}-${u.position}`} className="template-editor__unknown" role="alert">
          {u.suggestion
            ? t('mail.templates.editor.unknownWithSuggestion', {
                key: `{${u.key}}`,
                suggestion: `{${u.suggestion}}`,
              })
            : t('mail.templates.editor.unknown', { key: `{${u.key}}` })}
        </p>
      ));
  }

  const incomplete = !form.name.trim() || !form.subject.trim() || !form.body.trim();

  return (
    <section className="template-editor" aria-labelledby="template-editor-title">
      <div className="template-editor__header">
        <h2 id="template-editor-title">
          {template ? template.name : t('mail.templates.editor.newTitle')}
        </h2>
        <button type="button" className="button" onClick={onClose}>
          {t('mail.templates.editor.close')}
        </button>
      </div>

      {template && (
        <div className="template-editor__tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'edit'}
            onClick={() => setTab('edit')}
          >
            {canEdit ? t('mail.templates.editor.editTab') : t('mail.templates.editor.viewTab')}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'history'}
            onClick={() => setTab('history')}
          >
            {t('mail.templates.editor.historyTab')}
          </button>
        </div>
      )}

      {tab === 'history' && template ? (
        <RecordTimeline entityType="email_template" entityId={template.id} />
      ) : (
        <div className="template-editor__grid">
          <form className="template-editor__form" onSubmit={onSubmit}>
            {conflict && (
              <p className="template-editor__conflict" role="alert">
                {t('mail.templates.editor.conflict', { name: conflict })}
              </p>
            )}
            {error && <p role="alert">{error}</p>}

            <label htmlFor={ids.name}>{t('mail.templates.fields.name')}</label>
            <input
              id={ids.name}
              value={form.name}
              maxLength={100}
              disabled={!canEdit}
              onChange={(event) => set('name', event.target.value)}
            />

            <label htmlFor={ids.purpose}>{t('mail.templates.fields.purpose')}</label>
            <select
              id={ids.purpose}
              value={form.purpose}
              disabled={!canEdit}
              onChange={(event) => choosePurpose(event.target.value as TemplateValues['purpose'])}
            >
              {PURPOSES.map((purpose) => (
                <option key={purpose} value={purpose}>
                  {t(`fields.email_template.purpose.${purpose}`)}
                </option>
              ))}
            </select>

            {form.purpose === 'follow_up' && (
              <>
                <label htmlFor={ids.attempt}>{t('mail.templates.editor.attemptNumber')}</label>
                <select
                  id={ids.attempt}
                  value={form.attempt_number ?? ''}
                  disabled={!canEdit}
                  onChange={(event) =>
                    set('attempt_number', event.target.value ? Number(event.target.value) : null)
                  }
                >
                  <option value="">{t('mail.templates.editor.attemptAll')}</option>
                  {ATTEMPT_NUMBERS.map((attempt) => (
                    <option key={attempt} value={attempt}>
                      {attempt}
                    </option>
                  ))}
                </select>
              </>
            )}

            <label htmlFor={ids.language}>{t('mail.templates.fields.language')}</label>
            <select
              id={ids.language}
              value={form.language}
              disabled={!canEdit}
              onChange={(event) =>
                set('language', event.target.value as TemplateValues['language'])
              }
            >
              {LANGUAGES.map((language) => (
                <option key={language} value={language}>
                  {t(`fields.email_template.language.${language}`)}
                </option>
              ))}
            </select>

            {canEdit && (
              <>
                <label htmlFor={ids.variable}>{t('mail.templates.editor.insertVariable')}</label>
                <select
                  id={ids.variable}
                  value=""
                  onChange={(event) => insertVariable(event.target.value)}
                >
                  <option value="">{t('mail.templates.editor.chooseVariable')}</option>
                  {(variables.data ?? []).map((variable) => (
                    <option key={variable.key} value={variable.key}>
                      {variable.label_sv}
                    </option>
                  ))}
                </select>
              </>
            )}

            <label htmlFor={ids.subject}>{t('mail.templates.fields.subject')}</label>
            <input
              id={ids.subject}
              ref={subjectRef}
              value={form.subject}
              maxLength={200}
              disabled={!canEdit}
              onFocus={() => (lastField.current = SUBJECT)}
              onChange={(event) => set('subject', event.target.value)}
            />
            {unknownMessages(SUBJECT)}

            <label htmlFor={ids.body}>{t('mail.templates.fields.body')}</label>
            <textarea
              id={ids.body}
              ref={bodyRef}
              value={form.body}
              rows={12}
              maxLength={5000}
              disabled={!canEdit}
              onFocus={() => (lastField.current = BODY)}
              onChange={(event) => set('body', event.target.value)}
            />
            {unknownMessages(BODY)}

            <label className="template-editor__toggle">
              <input
                type="checkbox"
                checked={form.is_default}
                disabled={!canEdit}
                onChange={(event) => toggleDefault(event.target.checked)}
              />
              {form.purpose === 'follow_up' && form.attempt_number !== null
                ? t('mail.templates.editor.defaultForAttempt', { attempt: form.attempt_number })
                : t('mail.templates.editor.defaultFor', {
                    purpose: t(`fields.email_template.purpose.${form.purpose}`),
                  })}
            </label>

            {canEdit && (
              <div className="template-editor__actions">
                <button
                  type="submit"
                  className="button button--primary"
                  disabled={saving || !dirty || incomplete || unknown.length > 0}
                >
                  {t('mail.templates.editor.save')}
                </button>
              </div>
            )}
          </form>

          <TemplatePreview
            subject={form.subject}
            body={form.body}
            language={form.language}
            attemptNumber={form.purpose === 'follow_up' ? form.attempt_number : null}
            onResult={onPreview}
          />
        </div>
      )}

      {replacing && (
        <ConfirmMailDialog
          title={t('mail.templates.editor.replaceDefaultTitle')}
          text={t('mail.templates.editor.replaceDefault', { name: replacing.name })}
          confirmLabel={t('mail.templates.editor.replaceDefaultConfirm')}
          busy={false}
          onConfirm={() => {
            set('is_default', true);
            setReplacing(null);
          }}
          onCancel={() => setReplacing(null)}
        />
      )}
    </section>
  );
}
