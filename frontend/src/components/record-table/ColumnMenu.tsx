import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type EntityField, fieldLabelText } from '@/api/meta';

import { Popover } from './Popover';

interface ColumnMenuProps {
  fields: EntityField[];
  /** Visible columns in order; the first one is the sticky name column. */
  columns: string[];
  onChange: (columns: string[]) => void;
}

/**
 * Kolumner: show or hide columns and change their order, by dragging or with the arrow
 * buttons (keyboard). The first (name) column always stays first.
 */
export function ColumnMenu({ fields, columns, onChange }: ColumnMenuProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [dragging, setDragging] = useState<string | null>(null);
  const [first, ...rest] = columns;
  const hidden = fields.filter((f) => !columns.includes(f.name) && f.name !== first);
  const label = (name: string) => {
    const field = fields.find((f) => f.name === name);
    return field ? fieldLabelText(field, t as unknown as (key: string) => string) : name;
  };

  function move(name: string, offset: number) {
    const index = rest.indexOf(name);
    const target = index + offset;
    if (index < 0 || target < 0 || target >= rest.length) return;
    const next = [...rest];
    next.splice(index, 1);
    next.splice(target, 0, name);
    onChange([first ?? '', ...next]);
  }

  function drop(target: string) {
    if (!dragging || dragging === target) return;
    const next = rest.filter((c) => c !== dragging);
    next.splice(next.indexOf(target), 0, dragging);
    onChange([first ?? '', ...next]);
    setDragging(null);
  }

  return (
    <div className="record-table__popover-anchor">
      <button
        type="button"
        className="button"
        aria-expanded={open}
        disabled={fields.length === 0}
        onClick={() => setOpen((v) => !v)}
      >
        {t('recordTable.columns')}
      </button>
      {open && (
        <Popover role="dialog" aria-label={t('recordTable.columns')}>
          <ul className="record-table__menu-list">
            {rest.map((name, index) => (
              <li
                key={name}
                draggable
                onDragStart={() => setDragging(name)}
                onDragOver={(event) => event.preventDefault()}
                onDrop={() => drop(name)}
                className="record-table__column-item"
              >
                <label>
                  <input
                    type="checkbox"
                    checked
                    onChange={() => onChange(columns.filter((c) => c !== name))}
                  />{' '}
                  {label(name)}
                </label>
                <button
                  type="button"
                  className="button"
                  disabled={index === 0}
                  aria-label={t('recordTable.moveLeft', { column: label(name) })}
                  onClick={() => move(name, -1)}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="button"
                  disabled={index === rest.length - 1}
                  aria-label={t('recordTable.moveRight', { column: label(name) })}
                  onClick={() => move(name, 1)}
                >
                  ↓
                </button>
              </li>
            ))}
            {hidden.map((field) => (
              <li key={field.name} className="record-table__column-item">
                <label>
                  <input
                    type="checkbox"
                    checked={false}
                    onChange={() => onChange([...columns, field.name])}
                  />{' '}
                  {fieldLabelText(field, t as unknown as (key: string) => string)}
                </label>
              </li>
            ))}
          </ul>
        </Popover>
      )}
    </div>
  );
}
