import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { EntityField } from '@/api/meta';
import type { RecordEntity } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';
import { renderCell } from '@/components/record-table/cells';

import { FieldEditor, isEditableField } from './FieldEditor';
import './fields.css';

interface EditableFieldProps {
  entity: RecordEntity;
  field: EntityField;
  row: RecordRow;
  label: string;
  /** Läsare and deleted records: the value only, with the read-only tooltip. */
  readOnly: boolean;
}

function isEmpty(node: unknown): boolean {
  return node === '' || node === null || node === undefined;
}

/**
 * A field on the record page (#39): its value, and its editor in place on click or Enter.
 * An empty field says "Lägg till…".
 */
export function EditableField({ entity, field, row, label, readOnly }: EditableFieldProps) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const value = renderCell(field, row);
  const editable = !readOnly && isEditableField(field);

  if (editing) {
    return (
      <FieldEditor
        entity={entity}
        field={field}
        row={row}
        label={label}
        onDone={() => setEditing(false)}
      />
    );
  }
  if (!editable) {
    return (
      <span
        className="field-value field-value--readonly"
        title={readOnly && isEditableField(field) ? t('tenancy.readOnly') : undefined}
      >
        {isEmpty(value) ? '–' : value}
      </span>
    );
  }
  return (
    <button
      type="button"
      className={isEmpty(value) ? 'field-value field-value--empty' : 'field-value'}
      aria-label={t('recordPage.edit', { field: label })}
      onClick={() => setEditing(true)}
    >
      {isEmpty(value) ? t('recordPage.addValue') : value}
    </button>
  );
}
