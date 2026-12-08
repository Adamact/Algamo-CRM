import { useQuery } from '@tanstack/react-query';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useDebounced } from '@/api/duplicates';
import type { ImportEntity } from '@/api/imports';
import { type SearchEntity, searchRecords } from '@/api/search';

import '@/components/records/records.css';

const SEARCH_ENTITY = {
  company: 'company',
  contact: 'person',
  deal: 'deal',
} as const satisfies Record<ImportEntity, SearchEntity>;

interface RecordPickerProps {
  slug: string;
  entity: ImportEntity;
  onPick: (record: { id: string; name: string }) => void;
  onCancel: () => void;
}

/**
 * "Uppdatera befintlig…" (#59): search the organization's records of the row's type (the
 * ⌘K search, #51, which only ever sees the caller's organization) and pick one.
 */
export function RecordPicker({ slug, entity, onPick, onCancel }: RecordPickerProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  const debounced = useDebounced(query.trim());
  const enabled = debounced.length >= 2;
  const results = useQuery({
    queryKey: ['org', slug, 'search', debounced],
    queryFn: ({ signal }) => searchRecords(slug, debounced, signal),
    enabled,
  });
  const records = enabled ? (results.data?.groups[SEARCH_ENTITY[entity]] ?? []) : [];

  useEffect(() => {
    input.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onCancel();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onCancel]);

  let state = null;
  if (!enabled) state = t('imports.review.picker.searchHint');
  else if (results.isPending) state = t('imports.review.picker.searching');
  else if (records.length === 0) state = t('imports.review.picker.noResults');

  return (
    <div className="dialog-backdrop">
      <div
        className="dialog import-picker"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId}>{t('imports.review.picker.title')}</h2>
        <label htmlFor={inputId}>{t('imports.review.picker.search')}</label>
        <input
          ref={input}
          id={inputId}
          type="search"
          value={query}
          autoComplete="off"
          onChange={(event) => setQuery(event.target.value)}
        />
        {state ? (
          <p className="import-picker__state" role="status">
            {state}
          </p>
        ) : (
          <ul className="import-picker__results">
            {records.map((record) => (
              <li key={record.id}>
                <button
                  type="button"
                  className="import-picker__result"
                  aria-label={t('imports.review.picker.choose', { name: record.name })}
                  onClick={() => onPick({ id: record.id, name: record.name })}
                >
                  {record.name}
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('imports.review.picker.cancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
