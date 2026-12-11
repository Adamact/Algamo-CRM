import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { CustomType } from '@/api/customFields';
import type { ImportEntity } from '@/api/imports';

import '@/components/records/records.css';

import { GROUP_LABELS } from './labels';

/** The types offered here: the ones a spreadsheet column can hold. */
const TYPES = {
  text: 'customFields.types.text',
  long_text: 'customFields.types.long_text',
  number: 'customFields.types.number',
  money: 'customFields.types.money',
  date: 'customFields.types.date',
  boolean: 'customFields.types.boolean',
  select: 'customFields.types.select',
  url: 'customFields.types.url',
  email: 'customFields.types.email',
} as const satisfies Partial<Record<CustomType, string>>;

type OfferedType = keyof typeof TYPES;

export interface NewField {
  entity: ImportEntity;
  label: string;
  type: OfferedType;
  options: string[];
}

interface CreateFieldDialogProps {
  header: string;
  entities: readonly ImportEntity[];
  suggestedType: CustomType;
  suggestedOptions: string[];
  busy: boolean;
  error: string | null;
  onCreate: (field: NewField) => void;
  onCancel: () => void;
}

/**
 * "+ Skapa nytt fält…" (#57, org admins): a custom field (#47) prefilled from the column,
 * created through the custom-field API (its history and audit happen there).
 */
export function CreateFieldDialog({
  header,
  entities,
  suggestedType,
  suggestedOptions,
  busy,
  error,
  onCreate,
  onCancel,
}: CreateFieldDialogProps) {
  const { t } = useTranslation();
  const ids = useId();
  const labelInput = useRef<HTMLInputElement>(null);
  const [label, setLabel] = useState(header.slice(0, 100));
  const [type, setType] = useState<OfferedType>(
    suggestedType in TYPES ? (suggestedType as OfferedType) : 'text',
  );
  const [entity, setEntity] = useState<ImportEntity>(entities[0] ?? 'company');
  const [options, setOptions] = useState(suggestedOptions.join('\n'));

  useEffect(() => {
    labelInput.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onCancel();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onCancel]);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = label.trim();
    if (!trimmed) return;
    onCreate({
      entity,
      label: trimmed,
      type,
      options:
        type === 'select'
          ? options
              .split('\n')
              .map((option) => option.trim())
              .filter(Boolean)
          : [],
    });
  }

  return (
    <div className="dialog-backdrop">
      <form
        className="dialog import-create-field"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${ids}-title`}
        onSubmit={submit}
      >
        <h2 id={`${ids}-title`}>{t('imports.map.create.title')}</h2>
        <label htmlFor={`${ids}-label`}>{t('imports.map.create.label')}</label>
        <input
          ref={labelInput}
          id={`${ids}-label`}
          value={label}
          maxLength={100}
          required
          onChange={(event) => setLabel(event.target.value)}
        />
        <label htmlFor={`${ids}-type`}>{t('imports.map.create.type')}</label>
        <select
          id={`${ids}-type`}
          value={type}
          onChange={(event) => setType(event.target.value as OfferedType)}
        >
          {(Object.keys(TYPES) as OfferedType[]).map((key) => (
            <option key={key} value={key}>
              {t(TYPES[key])}
            </option>
          ))}
        </select>
        {entities.length > 1 && (
          <>
            <label htmlFor={`${ids}-entity`}>{t('imports.map.create.entity')}</label>
            <select
              id={`${ids}-entity`}
              value={entity}
              onChange={(event) => setEntity(event.target.value as ImportEntity)}
            >
              {entities.map((item) => (
                <option key={item} value={item}>
                  {t(GROUP_LABELS[item])}
                </option>
              ))}
            </select>
          </>
        )}
        {type === 'select' && (
          <>
            <label htmlFor={`${ids}-options`}>{t('imports.map.create.options')}</label>
            <textarea
              id={`${ids}-options`}
              rows={6}
              value={options}
              onChange={(event) => setOptions(event.target.value)}
            />
          </>
        )}
        {error && (
          <p className="import-upload__notice" role="alert">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" disabled={busy} onClick={onCancel}>
            {t('imports.map.create.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy || !label.trim()}>
            {t('imports.map.create.submit')}
          </button>
        </div>
      </form>
    </div>
  );
}
