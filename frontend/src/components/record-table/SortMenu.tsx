import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type EntityField, fieldLabelText } from '@/api/meta';
import type { SortItem } from '@/lib/filters';

import { Popover } from './Popover';

interface SortMenuProps {
  fields: EntityField[];
  sorts: SortItem[];
  onChange: (sorts: SortItem[]) => void;
}

/** Sortera: up to three levels, each a field and a direction. */
export function SortMenu({ fields, sorts, onChange }: SortMenuProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const ids = useId();
  const sortable = fields.filter((f) => f.sortable);
  const unused = sortable.filter((f) => !sorts.some((s) => s.field === f.name));

  function update(index: number, next: SortItem) {
    onChange(sorts.map((s, i) => (i === index ? next : s)));
  }

  return (
    <div className="record-table__popover-anchor">
      <button
        type="button"
        className="button"
        aria-expanded={open}
        disabled={sortable.length === 0}
        onClick={() => setOpen((v) => !v)}
      >
        {t('recordTable.sort')}
        {sorts.length > 0 && ` (${sorts.length})`}
      </button>
      {open && (
        <Popover role="dialog" aria-label={t('recordTable.sort')}>
          {sorts.length === 0 && <p>{t('recordTable.noSort')}</p>}
          <ol className="record-table__menu-list">
            {sorts.map((sort, index) => (
              <li key={sort.field}>
                <select
                  aria-label={t('recordTable.sortField', { level: index + 1 })}
                  value={sort.field}
                  onChange={(e) => update(index, { ...sort, field: e.target.value })}
                >
                  {sortable
                    .filter((f) => f.name === sort.field || !sorts.some((s) => s.field === f.name))
                    .map((f) => (
                      <option key={f.name} value={f.name}>
                        {fieldLabelText(f, t as unknown as (key: string) => string)}
                      </option>
                    ))}
                </select>
                <select
                  id={`${ids}-${index}`}
                  aria-label={t('recordTable.sortDirection', { level: index + 1 })}
                  value={sort.desc ? 'desc' : 'asc'}
                  onChange={(e) => update(index, { ...sort, desc: e.target.value === 'desc' })}
                >
                  <option value="asc">{t('recordTable.ascending')}</option>
                  <option value="desc">{t('recordTable.descending')}</option>
                </select>
                <button
                  type="button"
                  className="button"
                  aria-label={t('recordTable.removeSort', { level: index + 1 })}
                  onClick={() => onChange(sorts.filter((_, i) => i !== index))}
                >
                  ×
                </button>
              </li>
            ))}
          </ol>
          {sorts.length < 3 && unused[0] && (
            <button
              type="button"
              className="button"
              onClick={() => onChange([...sorts, { field: unused[0]?.name ?? '', desc: false }])}
            >
              {t('recordTable.addSort')}
            </button>
          )}
        </Popover>
      )}
    </div>
  );
}
