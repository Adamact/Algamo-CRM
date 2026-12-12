import { useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useTemplates, useTemplateVariables } from '@/features/mail/templates/api';

export interface TextChoice {
  mode: 'template' | 'own';
  templateId: string;
  subject: string;
  body: string;
  name: string;
}

interface TemplateStepProps {
  value: TextChoice;
  onChange: (value: TextChoice) => void;
  busy: boolean;
  error: string | null;
  onBack: () => void;
  onNext: () => void;
}

const PURPOSES = new Set(['outreach', 'other']);

/** Step 2, "Mall": a template (Första kontakt or Övrigt) or the member's own text. */
export function TemplateStep({ value, onChange, busy, error, onBack, onNext }: TemplateStepProps) {
  const { t } = useTranslation();
  const templates = (useTemplates(false).data ?? []).filter(
    (template) => PURPOSES.has(template.purpose) && template.deleted_at === null,
  );
  const variables = useTemplateVariables().data ?? [];
  const ids = {
    name: useId(),
    template: useId(),
    subject: useId(),
    body: useId(),
    variable: useId(),
  };
  const subjectRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const lastField = useRef<'subject' | 'body'>('body');
  const set = (patch: Partial<TextChoice>) => onChange({ ...value, ...patch });

  function insertVariable(key: string) {
    if (!key) return;
    const field = lastField.current;
    const element = field === 'subject' ? subjectRef.current : bodyRef.current;
    const text = value[field];
    const token = `{${key}}`;
    const from = element?.selectionStart ?? text.length;
    const to = element?.selectionEnd ?? from;
    set({ [field]: text.slice(0, from) + token + text.slice(to) });
  }

  const ready =
    value.mode === 'template'
      ? Boolean(value.templateId)
      : value.subject.trim() !== '' && value.body.trim() !== '';

  return (
    <div className="batch-outreach__step">
      <label htmlFor={ids.name}>{t('batchOutreach.template.name')}</label>
      <input
        id={ids.name}
        value={value.name}
        maxLength={200}
        onChange={(event) => set({ name: event.target.value })}
      />
      <fieldset className="batch-outreach__modes">
        <legend>{t('batchOutreach.template.textLegend')}</legend>
        <label>
          <input
            type="radio"
            name="batch-text-mode"
            checked={value.mode === 'template'}
            onChange={() => set({ mode: 'template' })}
          />
          {t('batchOutreach.template.useTemplate')}
        </label>
        <label>
          <input
            type="radio"
            name="batch-text-mode"
            checked={value.mode === 'own'}
            onChange={() => set({ mode: 'own' })}
          />
          {t('batchOutreach.template.writeOwn')}
        </label>
      </fieldset>
      {value.mode === 'template' ? (
        <>
          <label htmlFor={ids.template}>{t('batchOutreach.template.template')}</label>
          <select
            id={ids.template}
            value={value.templateId}
            onChange={(event) => set({ templateId: event.target.value })}
          >
            <option value="">{t('batchOutreach.template.chooseTemplate')}</option>
            {templates.map((template) => (
              <option key={template.id} value={template.id}>
                {template.name} ({t(`fields.email_template.purpose.${template.purpose}`)})
              </option>
            ))}
          </select>
          {templates.length === 0 && <p className="muted">{t('batchOutreach.template.none')}</p>}
        </>
      ) : (
        <>
          <label htmlFor={ids.variable}>{t('mail.templates.editor.insertVariable')}</label>
          <select
            id={ids.variable}
            value=""
            onChange={(event) => insertVariable(event.target.value)}
          >
            <option value="">{t('mail.templates.editor.chooseVariable')}</option>
            {variables.map((variable) => (
              <option key={variable.key} value={variable.key}>
                {variable.label_sv}
              </option>
            ))}
          </select>
          <label htmlFor={ids.subject}>{t('mail.templates.fields.subject')}</label>
          <input
            id={ids.subject}
            ref={subjectRef}
            value={value.subject}
            maxLength={255}
            onFocus={() => (lastField.current = 'subject')}
            onChange={(event) => set({ subject: event.target.value })}
          />
          <label htmlFor={ids.body}>{t('mail.templates.fields.body')}</label>
          <textarea
            id={ids.body}
            ref={bodyRef}
            rows={10}
            value={value.body}
            maxLength={20000}
            onFocus={() => (lastField.current = 'body')}
            onChange={(event) => set({ body: event.target.value })}
          />
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="batch-outreach__actions">
        <button type="button" className="button" onClick={onBack}>
          {t('batchOutreach.back')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={!ready || busy}
          onClick={onNext}
        >
          {busy ? t('batchOutreach.template.rendering') : t('batchOutreach.next')}
        </button>
      </div>
    </div>
  );
}
