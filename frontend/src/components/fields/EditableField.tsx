import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { EntityField } from '@/api/meta';
import type { RecordEntity } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';
import { renderCell } from '@/components/record-table/cells';
import { Sheet } from '@/components/shell/Sheet';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';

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
 * An empty field says "Lägg till…". On a phone (#132) the editor opens full screen, with
 * the same save as on a desktop (same endpoint, same field history).
 */
export function EditableField({ entity, field, row, label, readOnly }: EditableFieldProps) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const value = renderCell(field, row);
  const editable = !readOnly && isEditableField(field);

  if (editing && !isMobile) {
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
    <>
      <button
        ref={buttonRef}
        type="button"
        className={isEmpty(value) ? 'field-value field-value--empty' : 'field-value'}
        onClick={() => setEditing(true)}
      >
        {/* Named by its content, so the name contains the value shown (WCAG 2.5.3):
            "Ändra Ort: Västerås". */}
        <span className="visually-hidden">{t('recordPage.edit', { field: label })} </span>
        {isEmpty(value) ? t('recordPage.addValue') : value}
      </button>
      {editing && isMobile && (
        <Sheet
          variant="full"
          title={label}
          onClose={() => setEditing(false)}
          returnFocusTo={buttonRef}
        >
          <div className="field-sheet">
            <FieldEditor
              entity={entity}
              field={field}
              row={row}
              label={label}
              onDone={() => setEditing(false)}
              showActions
            />
          </div>
        </Sheet>
      )}
    </>
  );
}
