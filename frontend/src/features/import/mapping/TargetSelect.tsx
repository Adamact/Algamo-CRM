import { useTranslation } from 'react-i18next';

import type { ImportEntity, ImportTargets } from '@/api/imports';

import { type ColumnTarget, IGNORE, NOTE } from './autoMap';
import { fieldLabel, GROUP_LABELS, GROUP_ORDER } from './labels';

const CREATE = 'create';

function encode(target: ColumnTarget): string {
  return target.kind === 'field' ? `${target.entity}.${target.field}` : target.kind;
}

function decode(value: string): ColumnTarget {
  if (value === 'note') return NOTE;
  if (value === 'ignore') return IGNORE;
  const dot = value.indexOf('.');
  return {
    kind: 'field',
    entity: value.slice(0, dot) as ImportEntity,
    field: value.slice(dot + 1),
  };
}

interface TargetSelectProps {
  id: string;
  label: string;
  value: ColumnTarget;
  targets: ImportTargets;
  disabled: boolean;
  onChange: (target: ColumnTarget) => void;
  /** Org admins: "+ Skapa nytt fält…" opens the dialog instead of choosing a target. */
  onCreate?: () => void;
}

/** Where a column goes: grouped "Företag", "Kontaktperson", "Affär" and "Övrigt". */
export function TargetSelect({
  id,
  label,
  value,
  targets,
  disabled,
  onChange,
  onCreate,
}: TargetSelectProps) {
  const { t } = useTranslation();
  const groups = GROUP_ORDER.flatMap((entity) => {
    const found = targets.entities.find((item) => item.entity === entity);
    return found ? [found] : [];
  });
  return (
    <select
      id={id}
      aria-label={label}
      value={encode(value)}
      disabled={disabled}
      onChange={(event) => {
        if (event.target.value === CREATE) onCreate?.();
        else onChange(decode(event.target.value));
      }}
    >
      {groups.map(({ entity, fields }) => (
        <optgroup key={entity} label={t(GROUP_LABELS[entity])}>
          {fields.map((field) => (
            <option key={field.field} value={`${entity}.${field.field}`}>
              {fieldLabel(entity, field, t)}
            </option>
          ))}
        </optgroup>
      ))}
      <optgroup label={t('imports.map.groups.other')}>
        <option value="ignore">{t('imports.map.ignore')}</option>
        <option value="note">{t('imports.map.note')}</option>
        {onCreate && <option value={CREATE}>{t('imports.map.createField')}</option>}
      </optgroup>
    </select>
  );
}
