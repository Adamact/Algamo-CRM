import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type OptionField,
  type OptionObject,
  type OptionSettings,
  settingsApi,
  useOptionSettings,
  useRefreshKunderSettings,
} from '@/api/settingsKunder';
import { SettingsDialog } from '@/features/settings/SettingsDialog';
import {
  ColorSelect,
  MoveButtons,
  moveItem,
  useRowDrag,
  useSettingsAction,
} from '@/features/settings/shared';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { TableScroll } from '@/components/table/TableScroll';

/** The select fields of one object with "Redigera alternativ" per field. */
export function OptionFields({ objectType }: { objectType: OptionObject }) {
  const { t } = useTranslation();
  const fields = useOptionSettings(objectType);

  if (fields.isPending) return <p>{t('common.loading')}</p>;
  if (fields.isError) return <p role="alert">{t('errors.generic')}</p>;
  if (fields.data.length === 0) {
    return <p className="kunder-settings__muted">{t('kunderSettings.fields.noSelectFields')}</p>;
  }
  return (
    <>
      {fields.data.map((field) => (
        <OptionEditor key={field.field_key} objectType={objectType} field={field} />
      ))}
    </>
  );
}

interface OptionEditorProps {
  objectType: OptionObject;
  field: OptionField;
}

/**
 * One field's options: rename the label (the value never changes), recolor, reorder,
 * default, deactivate and reactivate, add. System options cannot be deactivated.
 */
export function OptionEditor({ objectType, field }: OptionEditorProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canEdit = usePermission('org.settings.update');
  const refresh = useRefreshKunderSettings();
  const { busy, run } = useSettingsAction(refresh);
  const [editing, setEditing] = useState(false);
  const [newLabel, setNewLabel] = useState('');
  const [deactivating, setDeactivating] = useState<OptionSettings | null>(null);
  const slug = organization.slug;
  const fieldLabel = t(field.label_key as never);
  const options = field.options;

  function move(from: number, to: number) {
    void run(() =>
      settingsApi.reorderOptions(
        slug,
        objectType,
        field.field_key,
        moveItem(options, from, to).map((o) => o.id),
      ),
    );
  }
  const dragProps = useRowDrag(move);

  function update(option: OptionSettings, changes: Parameters<typeof settingsApi.updateOption>[2]) {
    return run(() => settingsApi.updateOption(slug, option, changes));
  }

  return (
    <section className="kunder-settings__card" aria-label={fieldLabel}>
      <div className="kunder-settings__card-head">
        <h3>{fieldLabel}</h3>
        {canEdit && (
          <button
            type="button"
            className="button button--small kunder-settings__actions--end"
            aria-expanded={editing}
            onClick={() => setEditing(!editing)}
          >
            {editing
              ? t('kunderSettings.fields.doneEditing')
              : t('kunderSettings.fields.editOptions')}
          </button>
        )}
      </div>
      <TableScroll label={t('kunderSettings.fields.optionsOf', { label: fieldLabel })}>
        <table className="kunder-settings__table">
          <thead>
            <tr>
              <th scope="col">{t('kunderSettings.fields.columns.label')}</th>
              <th scope="col">{t('kunderSettings.fields.columns.color')}</th>
              <th scope="col">{t('kunderSettings.fields.columns.default')}</th>
              <th scope="col">{t('kunderSettings.fields.columns.usage')}</th>
              <th scope="col">{t('kunderSettings.fields.columns.status')}</th>
              {editing && (
                <th scope="col">
                  <span className="visually-hidden">{t('kunderSettings.columns.actions')}</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {options.map((option, index) => (
              <tr key={option.id} {...(editing && !busy ? dragProps(index) : {})}>
                <td>
                  {editing ? (
                    <LabelInput
                      key={option.updated_at}
                      option={option}
                      busy={busy}
                      onSave={(label) => void update(option, { label })}
                    />
                  ) : (
                    option.label
                  )}
                </td>
                <td>
                  {editing ? (
                    <ColorSelect
                      label={t('kunderSettings.fields.optionColor', { label: option.label })}
                      value={option.color}
                      disabled={busy}
                      onChange={(color) => void update(option, { color })}
                    />
                  ) : option.color ? (
                    t(`settings.colors.${option.color}` as never)
                  ) : (
                    ''
                  )}
                </td>
                <td>
                  {editing ? (
                    <input
                      type="radio"
                      name={`default-${field.field_key}`}
                      aria-label={t('kunderSettings.fields.makeDefault', { label: option.label })}
                      checked={option.is_default}
                      disabled={busy || !option.is_active}
                      onChange={() => void update(option, { is_default: true })}
                    />
                  ) : option.is_default ? (
                    t('kunderSettings.fields.isDefault')
                  ) : (
                    ''
                  )}
                </td>
                <td>{option.usage}</td>
                <td>
                  {option.is_active
                    ? t('kunderSettings.fields.active')
                    : t('kunderSettings.fields.inactive')}
                </td>
                {editing && (
                  <td>
                    <span className="kunder-settings__actions">
                      <MoveButtons
                        index={index}
                        count={options.length}
                        name={option.label}
                        disabled={busy}
                        onMove={move}
                      />
                      {option.is_active ? (
                        <button
                          type="button"
                          className="button button--small"
                          disabled={busy || option.is_system}
                          title={
                            option.is_system ? t('kunderSettings.fields.systemTooltip') : undefined
                          }
                          aria-label={t('kunderSettings.fields.deactivateNamed', {
                            label: option.label,
                          })}
                          onClick={() => setDeactivating(option)}
                        >
                          {t('kunderSettings.fields.deactivate')}
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="button button--small"
                          disabled={busy}
                          aria-label={t('kunderSettings.fields.reactivateNamed', {
                            label: option.label,
                          })}
                          onClick={() => void update(option, { is_active: true })}
                        >
                          {t('kunderSettings.fields.reactivate')}
                        </button>
                      )}
                    </span>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
      {editing && (
        <form
          className="kunder-settings__inline-form"
          onSubmit={(event) => {
            event.preventDefault();
            const label = newLabel.trim();
            if (!label) return;
            setNewLabel('');
            void run(() =>
              settingsApi.createOption(slug, {
                object_type: objectType,
                field_key: field.field_key,
                label,
              }),
            );
          }}
        >
          <input
            aria-label={t('kunderSettings.fields.newOptionFor', { field: fieldLabel })}
            placeholder={t('kunderSettings.fields.newOptionPlaceholder')}
            value={newLabel}
            maxLength={100}
            onChange={(event) => setNewLabel(event.target.value)}
          />
          <button type="submit" className="button" disabled={busy || !newLabel.trim()}>
            {t('kunderSettings.fields.addOption')}
          </button>
        </form>
      )}

      {deactivating && (
        <SettingsDialog
          title={t('kunderSettings.fields.deactivateTitle', { label: deactivating.label })}
          confirmLabel={t('kunderSettings.fields.deactivate')}
          busy={busy}
          onCancel={() => setDeactivating(null)}
          onConfirm={() => {
            const option = deactivating;
            setDeactivating(null);
            void update(option, { is_active: false });
          }}
        >
          <p>
            {deactivating.usage > 0
              ? t('kunderSettings.fields.deactivateInUse', { count: deactivating.usage })
              : t('kunderSettings.fields.deactivateUnused')}
          </p>
        </SettingsDialog>
      )}
    </section>
  );
}

function LabelInput({
  option,
  busy,
  onSave,
}: {
  option: OptionSettings;
  busy: boolean;
  onSave: (label: string) => void;
}) {
  const { t } = useTranslation();
  const [label, setLabel] = useState(option.label);
  return (
    <input
      aria-label={t('kunderSettings.fields.optionLabel', { label: option.label })}
      value={label}
      maxLength={100}
      disabled={busy}
      onChange={(event) => setLabel(event.target.value)}
      onBlur={() => {
        const next = label.trim();
        if (next && next !== option.label) onSave(next);
        else setLabel(option.label);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur();
      }}
    />
  );
}
