import { useQuery } from '@tanstack/react-query';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { fetchUndoPreview, startImportUndo, type UndoKept } from '@/api/imports';
import { storedFieldLabel } from '@/features/import/mapping/labels';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatCount } from '@/lib/format';

import { conflictReason, entityList } from './historyLabels';

import '@/components/records/records.css';

interface UndoImportDialogProps {
  slug: string;
  batchId: string;
  /** The undo runs: poll the batch. */
  onStarted: () => void;
  onKeep: () => void;
}

function keptName(item: UndoKept, unnamed: string): string {
  return item.name ?? unnamed;
}

/**
 * "Ångra import?" (#61): what goes to the Papperskorg, what goes back to its earlier
 * values, and what was changed after the import and is left alone, then "Ångra import".
 */
export function UndoImportDialog({ slug, batchId, onStarted, onKeep }: UndoImportDialogProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const keep = useRef<HTMLButtonElement>(null);
  const [includeConflicts, setIncludeConflicts] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const preview = useQuery({
    queryKey: ['org', slug, 'imports', batchId, 'undo-preview'],
    queryFn: () => fetchUndoPreview(slug, batchId),
    gcTime: 0,
  });

  useEffect(() => {
    keep.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onKeep();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onKeep]);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await startImportUndo(slug, batchId, includeConflicts);
      onStarted();
    } catch (failure) {
      setError(failure instanceof ApiError ? errorMessage(failure) : t('errors.generic'));
      setBusy(false);
    }
  }

  const data = preview.data;
  const unnamed = t('imports.history.unnamed');
  const lines: { key: string; text: string }[] = [];
  if (data) {
    const created = entityList(data.created, t);
    const updated = entityList(data.updated, t);
    const restored = entityList(data.restored, t);
    if (created)
      lines.push({ key: 'created', text: t('imports.history.undo.created', { list: created }) });
    if (updated)
      lines.push({ key: 'updated', text: t('imports.history.undo.updated', { list: updated }) });
    if (restored) {
      lines.push({ key: 'restored', text: t('imports.history.undo.restored', { list: restored }) });
    }
  }
  const conflicts = data?.conflict_count ?? 0;
  const fieldsKept = data?.fields_kept_count ?? 0;
  const nothing = data !== undefined && lines.length === 0 && conflicts === 0;

  let body;
  if (preview.isPending) {
    body = <p role="status">{t('common.loading')}</p>;
  } else if (preview.isError) {
    body = (
      <p role="alert">
        {preview.error instanceof ApiError ? errorMessage(preview.error) : t('errors.generic')}
      </p>
    );
  } else if (data) {
    body = (
      <>
        {lines.length > 0 && (
          <ul className="import-commit__lines">
            {lines.map((line) => (
              <li key={line.key}>{line.text}</li>
            ))}
          </ul>
        )}
        {nothing && <p>{t('imports.history.undo.nothing')}</p>}
        {conflicts > 0 && (
          <details className="import-undo__kept">
            <summary>
              {t('imports.history.undo.conflicts', {
                count: conflicts,
                formatted: formatCount(conflicts),
              })}
            </summary>
            <p>{t('imports.history.undo.conflictsHelp')}</p>
            <ul>
              {data.conflicts.map((item) => (
                <li key={item.record_id}>
                  {t('imports.history.undo.conflict', {
                    name: keptName(item, unnamed),
                    reason: conflictReason(item.reason, t),
                  })}
                </li>
              ))}
              {conflicts > data.conflicts.length && (
                <li>
                  {t('imports.history.undo.more', {
                    formatted: formatCount(conflicts - data.conflicts.length),
                  })}
                </li>
              )}
            </ul>
          </details>
        )}
        {fieldsKept > 0 && (
          <details className="import-undo__kept">
            <summary>
              {t('imports.history.undo.fieldsKept', {
                count: fieldsKept,
                formatted: formatCount(fieldsKept),
              })}
            </summary>
            <ul>
              {data.fields_kept.map((item) => (
                <li key={`${item.record_id}-${item.field}`}>
                  {t('imports.history.undo.fieldKept', {
                    field: storedFieldLabel(item.entity_type, item.field ?? '', t),
                    name: keptName(item, unnamed),
                  })}
                </li>
              ))}
              {fieldsKept > data.fields_kept.length && (
                <li>
                  {t('imports.history.undo.more', {
                    formatted: formatCount(fieldsKept - data.fields_kept.length),
                  })}
                </li>
              )}
            </ul>
          </details>
        )}
        {conflicts > 0 && (
          <label className="import-commit__understood">
            <input
              type="checkbox"
              checked={includeConflicts}
              onChange={(event) => setIncludeConflicts(event.target.checked)}
            />{' '}
            {t('imports.history.undo.includeConflicts')}
          </label>
        )}
      </>
    );
  }

  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>{t('imports.history.undo.title')}</h2>
        {body}
        {error && <p role="alert">{error}</p>}
        <div className="dialog__actions">
          <button ref={keep} type="button" className="button" onClick={onKeep}>
            {t('imports.history.undo.keep')}
          </button>
          <button
            type="button"
            className="button button--primary"
            disabled={busy || !data || nothing}
            onClick={() => void confirm()}
          >
            {t('imports.history.undo.confirm')}
          </button>
        </div>
      </div>
    </div>
  );
}
