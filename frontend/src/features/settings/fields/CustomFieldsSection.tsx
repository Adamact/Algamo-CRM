import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createCustomField,
  type CustomFieldDefinition,
  type CustomObject,
  CUSTOM_TYPES,
  type CustomType,
  customFieldsKey,
  type DefinitionInput,
  reorderCustomFields,
  updateCustomField,
  useCustomFields,
} from '@/api/customFields';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

const TYPE_KEYS = {
  text: 'customFields.types.text',
  long_text: 'customFields.types.long_text',
  number: 'customFields.types.number',
  money: 'customFields.types.money',
  date: 'customFields.types.date',
  boolean: 'customFields.types.boolean',
  select: 'customFields.types.select',
  multi_select: 'customFields.types.multi_select',
  url: 'customFields.types.url',
  email: 'customFields.types.email',
  user: 'customFields.types.user',
} as const satisfies Record<CustomType, string>;
// Arrow symbols for the reorder buttons (their names are in aria-label).
const UP = '↑';
const DOWN = '↓';

/** "Anpassade fält" on Inställningar → Fält och taggar (#47), one object tab at a time. */
export function CustomFieldsSection({ objectType }: { objectType: CustomObject }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const canEdit = usePermission('org.settings.update');
  const fields = useCustomFields(objectType);
  const [editing, setEditing] = useState<string | 'new' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const list = fields.data?.fields ?? [];
  const active = list.filter((f) => f.is_active).length;
  const max = fields.data?.max_active ?? 30;

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setError(null);
    try {
      await action();
      await queryClient.invalidateQueries({
        queryKey: customFieldsKey(organization.slug, objectType),
      });
      // The fields reach tables, record pages and filters through the meta endpoint.
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'meta'] });
      return true;
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.code === 'too_many_custom_fields'
          ? t('customFields.tooMany', { max })
          : caught instanceof ApiError && caught.code === 'custom_field_type_immutable'
            ? t('customFields.typeImmutable')
            : caught instanceof ApiError
              ? errorMessage(caught)
              : t('errors.generic'),
      );
      return false;
    }
  }

  function move(index: number, step: -1 | 1) {
    const ids = list.map((f) => f.id);
    const target = index + step;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target]!, ids[index]!];
    void run(() => reorderCustomFields(organization.slug, objectType, ids));
  }

  return (
    <section className="kunder-settings__section">
      <h2>{t('customFields.title')}</h2>
      <p className="settings-form__hint">{t('customFields.count', { count: active, max })}</p>
      {list.length === 0 && <p className="record-page__muted">{t('customFields.empty')}</p>}
      <ul className="custom-fields__list">
        {list.map((field, index) =>
          editing === field.id ? (
            <li key={field.id}>
              <DefinitionForm
                initial={field}
                onCancel={() => setEditing(null)}
                onSave={async (body) => {
                  if (await run(() => updateCustomField(organization.slug, field.id, body))) {
                    setEditing(null);
                  }
                }}
              />
            </li>
          ) : (
            <li key={field.id} className="custom-fields__row">
              <span>
                <strong>{field.label}</strong>{' '}
                <span className="record-page__muted">
                  {t(TYPE_KEYS[field.type])}
                  {field.is_required ? ` · ${t('customFields.required')}` : ''}
                  {field.is_active ? '' : ` · ${t('customFields.inactive')}`}
                </span>
              </span>
              {canEdit && (
                <span className="custom-fields__actions">
                  <button
                    type="button"
                    className="button button--link"
                    aria-label={t('customFields.moveUp', { label: field.label })}
                    disabled={index === 0}
                    onClick={() => move(index, -1)}
                  >
                    {UP}
                  </button>
                  <button
                    type="button"
                    className="button button--link"
                    aria-label={t('customFields.moveDown', { label: field.label })}
                    disabled={index === list.length - 1}
                    onClick={() => move(index, 1)}
                  >
                    {DOWN}
                  </button>
                  <button
                    type="button"
                    className="button button--link"
                    onClick={() => setEditing(field.id)}
                  >
                    {t('customFields.edit')}
                  </button>
                  <button
                    type="button"
                    className="button button--link"
                    onClick={() =>
                      void run(() =>
                        updateCustomField(organization.slug, field.id, {
                          is_active: !field.is_active,
                        }),
                      )
                    }
                  >
                    {field.is_active ? t('customFields.deactivate') : t('customFields.activate')}
                  </button>
                </span>
              )}
            </li>
          ),
        )}
      </ul>
      {error && (
        <p className="settings-form__error" role="alert">
          {error}
        </p>
      )}
      {canEdit &&
        (editing === 'new' ? (
          <DefinitionForm
            objectType={objectType}
            onCancel={() => setEditing(null)}
            onSave={async (body) => {
              if (await run(() => createCustomField(organization.slug, body))) setEditing(null);
            }}
          />
        ) : (
          <button type="button" className="button" onClick={() => setEditing('new')}>
            {t('customFields.new')}
          </button>
        ))}
    </section>
  );
}

function DefinitionForm({
  initial,
  objectType,
  onSave,
  onCancel,
}: {
  initial?: CustomFieldDefinition;
  objectType?: CustomObject;
  onSave: (body: DefinitionInput) => Promise<void>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ids = { label: useId(), type: useId(), help: useId(), options: useId() };
  const [label, setLabel] = useState(initial?.label ?? '');
  const [type, setType] = useState<CustomType>(initial?.type ?? 'text');
  const [help, setHelp] = useState(initial?.help_text ?? '');
  const [required, setRequired] = useState(initial?.is_required ?? false);
  const [options, setOptions] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const hasOptions = type === 'select' || type === 'multi_select';

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!label.trim()) return setProblem(t('customFields.labelRequired'));
    setProblem(null);
    const extra = hasOptions
      ? options
          .split('\n')
          .map((o) => o.trim())
          .filter(Boolean)
      : [];
    await onSave({
      ...(initial ? {} : { object_type: objectType, type }),
      label: label.trim(),
      help_text: help.trim() || null,
      is_required: required,
      ...(extra.length ? { options: extra } : {}),
    });
  }

  return (
    <form className="settings-form custom-fields__form" onSubmit={submit} noValidate>
      <label className="settings-form__field" htmlFor={ids.label}>
        <span>{t('customFields.label')}</span>
        <input
          id={ids.label}
          type="text"
          maxLength={100}
          value={label}
          onChange={(e) => setLabel(e.target.value)}
        />
      </label>
      <label className="settings-form__field" htmlFor={ids.type}>
        <span>{t('customFields.type')}</span>
        <select
          id={ids.type}
          value={type}
          disabled={Boolean(initial)}
          aria-describedby={initial ? `${ids.type}-hint` : undefined}
          onChange={(e) => setType(e.target.value as CustomType)}
        >
          {CUSTOM_TYPES.map((x) => (
            <option key={x} value={x}>
              {t(TYPE_KEYS[x])}
            </option>
          ))}
        </select>
        {initial && (
          <span id={`${ids.type}-hint`} className="settings-form__hint">
            {t('customFields.typeImmutable')}
          </span>
        )}
      </label>
      <label className="settings-form__field" htmlFor={ids.help}>
        <span>{t('customFields.helpText')}</span>
        <input
          id={ids.help}
          type="text"
          maxLength={500}
          value={help}
          onChange={(e) => setHelp(e.target.value)}
        />
      </label>
      <label className="custom-fields__check">
        <input type="checkbox" checked={required} onChange={(e) => setRequired(e.target.checked)} />
        {t('customFields.required')}
      </label>
      {hasOptions && (
        <label className="settings-form__field" htmlFor={ids.options}>
          <span>{initial ? t('customFields.addOptions') : t('customFields.options')}</span>
          <textarea
            id={ids.options}
            rows={3}
            value={options}
            onChange={(e) => setOptions(e.target.value)}
          />
          <span className="settings-form__hint">{t('customFields.optionsHint')}</span>
        </label>
      )}
      {problem && (
        <span className="settings-form__error" role="alert">
          {problem}
        </span>
      )}
      <div className="settings-form__actions">
        <button type="submit" className="button button--primary">
          {t('settings.save')}
        </button>
        <button type="button" className="button" onClick={onCancel}>
          {t('companies.cancel')}
        </button>
      </div>
    </form>
  );
}
