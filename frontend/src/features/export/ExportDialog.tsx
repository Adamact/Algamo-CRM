import { type FormEvent, useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { EntityField } from '@/api/meta';
import { type ExportFormat, exportView, type ViewExportRequest } from '@/api/export';
import { saveFile } from '@/api/gdpr';
import { useText } from '@/components/record-table/RecordTable';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { encodeFilters, encodeSort, type FilterItem, type SortItem } from '@/lib/filters';
import { formatCount } from '@/lib/format';
import { useOrg } from '@/org/useOrg';

import '@/components/records/records.css';
import './export.css';

const FORMATS = {
  xlsx: 'export.formats.xlsx',
  csv_excel: 'export.formats.csv_excel',
  csv_utf8: 'export.formats.csv_utf8',
} as const satisfies Record<ExportFormat, string>;

export interface ExportDialogProps {
  entityType: string;
  /** The list's title, e.g. "Företag": the sheet's name. */
  title: string;
  /** The saved view's name for the file name; null for the standard view. */
  viewName: string | null;
  search: string;
  filters: FilterItem[];
  sorts: SortItem[];
  /** The visible columns, in order. */
  columns: string[];
  fields: EntityField[];
  /** Columns never offered (e.g. Pipeline with one pipeline). */
  hiddenColumns: string[];
  /** Rows in the view ("1 204 rader exporteras"). */
  total: number;
  /** Ticked rows: "Endast markerade rader (12)"; null when none are ticked. */
  selectedIds: string[] | null;
  onClose: () => void;
}

/**
 * "Exportera" (#64): the view as Excel or CSV, exactly as the user sees it: filters,
 * sort, visible columns and order, unsaved changes included. The server rebuilds the
 * query; the client only sends the view's state and the labels it shows.
 */
export function ExportDialog(props: ExportDialogProps) {
  const { t } = useTranslation();
  const text = useText();
  const toast = useToast();
  const { organization } = useOrg();
  const titleId = useId();
  const [format, setFormat] = useState<ExportFormat>('xlsx');
  const [selectedOnly, setSelectedOnly] = useState(props.selectedIds !== null);
  const [includeHidden, setIncludeHidden] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { onClose } = props;

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const byName = new Map(props.fields.map((field) => [field.name, field]));
  const names = includeHidden
    ? [
        ...props.columns,
        ...props.fields
          .map((field) => field.name)
          .filter((name) => !props.columns.includes(name) && !props.hiddenColumns.includes(name)),
      ]
    : props.columns;
  const fields = names.map((name) => byName.get(name)).filter((f): f is EntityField => !!f);
  const count = selectedOnly && props.selectedIds ? props.selectedIds.length : props.total;

  function label(field: EntityField): string {
    return field.label ?? text(field.label_key);
  }

  function request(): ViewExportRequest {
    const options: ViewExportRequest['options'] = {};
    for (const field of fields) {
      if (!field.options) continue;
      options[field.name] = Object.fromEntries(
        field.options.map((option) => {
          const shown = option.label ?? (option.label_key ? text(option.label_key) : option.value);
          return [
            option.value,
            option.is_active === false ? t('recordTable.inactiveOption', { label: shown }) : shown,
          ];
        }),
      );
    }
    return {
      entity_type: props.entityType,
      format,
      search: props.search.trim() || null,
      filters: props.filters.length ? (JSON.parse(encodeFilters(props.filters)) as unknown[]) : [],
      sort: props.sorts.length ? encodeSort(props.sorts) : null,
      columns: fields.map((field) => ({ name: field.name, header: label(field) })),
      options,
      ids: selectedOnly ? props.selectedIds : null,
      title: props.title,
      view_name: props.viewName,
      labels: {
        yes: t('recordTable.yes'),
        no: t('recordTable.no'),
        currency: t('export.currency'),
        deleted: t('records.deletedName', { name: '{name}' }),
      },
    };
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { blob, filename } = await exportView(organization.slug, request());
      saveFile(blob, filename);
      toast({ message: t('export.done', { filename }), duration: 8000 });
      onClose();
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        className="dialog export-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={(event) => void submit(event)}
      >
        <h2 id={titleId}>{t('export.title')}</h2>
        <fieldset className="export-dialog__formats">
          <legend>{t('export.format')}</legend>
          {(Object.keys(FORMATS) as ExportFormat[]).map((value) => (
            <label key={value}>
              <input
                type="radio"
                name="export-format"
                value={value}
                checked={format === value}
                onChange={() => setFormat(value)}
              />{' '}
              {t(FORMATS[value])}
            </label>
          ))}
        </fieldset>
        {props.selectedIds !== null && (
          <label>
            <input
              type="checkbox"
              checked={selectedOnly}
              onChange={(event) => setSelectedOnly(event.target.checked)}
            />{' '}
            {t('export.selectedOnly', { count: props.selectedIds.length })}
          </label>
        )}
        <label>
          <input
            type="checkbox"
            checked={includeHidden}
            onChange={(event) => setIncludeHidden(event.target.checked)}
          />{' '}
          {t('export.includeHidden')}
        </label>
        <p className="export-dialog__count">
          {t('export.rows', { count, formatted: formatCount(count) })}
        </p>
        <p className="export-dialog__note">{t('export.personalData')}</p>
        {error && <p role="alert">{error}</p>}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('export.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy || count === 0}>
            {busy ? t('export.busy') : t('export.submit')}
          </button>
        </div>
      </form>
    </div>
  );
}
