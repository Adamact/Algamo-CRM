import {
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { type EntityField, useEntityFields } from '@/api/meta';
import { isRecordEntity } from '@/api/patchRecord';
import { type RecordRow, useRecords } from '@/api/records';
import { type EditorDone, FieldEditor, isEditableField } from '@/components/fields/FieldEditor';
import {
  cycleSort,
  decodeFilters,
  decodeSort,
  type FilterItem,
  type SortItem,
} from '@/lib/filters';
import { usePermission } from '@/org/usePermission';
import { orgPath, useOrg } from '@/org/useOrg';

import { renderCell } from './cells';
import { ColumnMenu } from './ColumnMenu';
import { FilterBar } from './FilterBar';
import { SortMenu } from './SortMenu';
import './record-table.css';

/** A plain signature for dynamic catalogue keys (the typed `t` is too deep for tsc here). */
export function useText(): (key: string, options?: Record<string, unknown>) => string {
  const { t } = useTranslation();
  return t as unknown as (key: string, options?: Record<string, unknown>) => string;
}

interface Layout {
  columns: string[];
  sorts: SortItem[];
  widths: Record<string, number>;
}

function storageKey(slug: string, entityType: string): string {
  return `crm.table.${slug}.${entityType}`;
}

function loadLayout(key: string): Partial<Layout> {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as Partial<Layout>) : {};
  } catch {
    return {};
  }
}

function saveLayout(key: string, layout: Layout): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(layout));
  } catch {
    // Private mode or a full storage: the layout lives in the URL anyway.
  }
}

export interface RecordTableProps {
  entityType: string;
  title: string;
  /** "{n} företag" with the total count. */
  countLabel: (count: number) => string;
  /** The default columns, first the (sticky) name column. */
  defaultColumns: string[];
  /** Columns to leave out entirely (e.g. Pipeline with only one pipeline). */
  hiddenColumns?: string[];
  emptyText: string;
  /** The create button ("Nytt företag"), shown only to members who can write. */
  createButton?: ReactNode;
  onOpen: (row: RecordRow) => void;
  /** The record page's URL: the name cell becomes a link (Ctrl/⌘-click: new tab). */
  rowHref?: (row: RecordRow) => string;
}

/**
 * The record table (#38): search, typed filter chips, sortable headers and a sort menu,
 * a column picker, resizable columns and infinite scroll. Search, filters, sort and
 * columns live in the URL (shareable within the org); without parameters the last layout
 * is restored from localStorage.
 */
export function RecordTable({
  entityType,
  title,
  countLabel,
  defaultColumns,
  hiddenColumns = [],
  emptyText,
  createButton,
  onOpen,
  rowHref,
}: RecordTableProps) {
  const { t } = useTranslation();
  const text = useText();
  const { organization } = useOrg();
  const meta = useEntityFields(entityType);
  const [params, setParams] = useSearchParams();
  const key = storageKey(organization.slug, entityType);
  const stored = useMemo(() => loadLayout(key), [key]);

  const search = params.get('q') ?? '';
  const filters = decodeFilters(params.get('f'));
  const sorts = params.has('s') ? decodeSort(params.get('s')) : (stored.sorts ?? []);
  const columns = (
    params.has('c')
      ? (params.get('c') ?? '').split(',').filter(Boolean)
      : (stored.columns ?? defaultColumns)
  ).filter((c) => !hiddenColumns.includes(c));
  const [widths, setWidths] = useState<Record<string, number>>(stored.widths ?? {});
  const [draft, setDraft] = useState(search);

  useEffect(() => {
    saveLayout(key, { columns, sorts, widths });
  }, [key, columns.join(','), JSON.stringify(sorts), JSON.stringify(widths)]); // eslint-disable-line react-hooks/exhaustive-deps

  // Search is debounced 250 ms before it reaches the URL and the server.
  useEffect(() => {
    if (draft === search) return;
    const timer = setTimeout(() => update({ q: draft }), 250);
    return () => clearTimeout(timer);
  }, [draft]); // eslint-disable-line react-hooks/exhaustive-deps

  function update(changes: { q?: string; f?: FilterItem[]; s?: SortItem[]; c?: string[] }) {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (changes.q !== undefined) {
          if (changes.q.trim()) next.set('q', changes.q);
          else next.delete('q');
        }
        if (changes.f !== undefined) {
          if (changes.f.length) next.set('f', JSON.stringify(changes.f));
          else next.delete('f');
        }
        if (changes.s !== undefined) {
          next.set('s', changes.s.map((s) => `${s.field}:${s.desc ? 'desc' : 'asc'}`).join(','));
        }
        if (changes.c !== undefined) next.set('c', changes.c.join(','));
        return next;
      },
      { replace: true },
    );
  }

  const records = useRecords(entityType, { search, filters, sorts });
  const fields = meta.data?.fields ?? [];
  const byName = new Map(fields.map((f) => [f.name, f]));
  const visible = columns
    .map((name) => byName.get(name))
    .filter((f): f is EntityField => Boolean(f));
  const rows = records.data?.pages.flatMap((page) => page.rows) ?? [];
  const total = records.data?.pages[0]?.total_count ?? 0;

  const sentinel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = sentinel.current;
    if (!node || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((entries) => {
      if (
        entries.some((e) => e.isIntersecting) &&
        records.hasNextPage &&
        !records.isFetchingNextPage
      ) {
        void records.fetchNextPage();
      }
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [records]);

  function startResize(event: MouseEvent<HTMLSpanElement>, name: string) {
    event.preventDefault();
    event.stopPropagation();
    const start = event.clientX;
    const width = widths[name] ?? byName.get(name)?.width ?? 160;
    function onMove(move: globalThis.MouseEvent) {
      setWidths((current) => ({ ...current, [name]: Math.max(60, width + move.clientX - start) }));
    }
    function onUp() {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    }
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }

  function canEditCell(field: EntityField): boolean {
    return canEdit && recordEntity !== null && isEditableField(field);
  }

  function moveFocus(r: number, c: number) {
    moved.current = true;
    setFocus({
      r: Math.max(0, Math.min(r, rows.length - 1)),
      c: Math.max(0, Math.min(c, visible.length - 1)),
    });
  }

  /** Grid keys when no editor is open: arrows move, Enter edits or opens the record. */
  function onGridKey(event: KeyboardEvent<HTMLTableSectionElement>) {
    if (editing) return;
    const { r, c } = focus;
    const moves: Record<string, [number, number]> = {
      ArrowUp: [r - 1, c],
      ArrowDown: [r + 1, c],
      ArrowLeft: [r, c - 1],
      ArrowRight: [r, c + 1],
    };
    const target = moves[event.key];
    if (target) {
      event.preventDefault();
      moveFocus(target[0], target[1]);
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      const row = rows[r];
      const field = visible[c];
      if (!row || !field) return;
      if (c > 0 && canEditCell(field)) setEditing({ rowId: row.id, field: field.name });
      else onOpen(row);
    }
  }

  /** After an editor: Tab moves to the next editable cell in the row and opens it. */
  function finishEdit(result: EditorDone, r: number, c: number) {
    setEditing(null);
    if (result === 'next') {
      const next = visible.findIndex((f, i) => i > c && canEditCell(f));
      const row = rows[r];
      const field = visible[next];
      if (next > 0 && row && field) {
        moveFocus(r, next);
        setEditing({ rowId: row.id, field: field.name });
        return;
      }
    }
    moveFocus(r, c);
  }

  const canEdit = usePermission('records.write');
  const recordEntity = isRecordEntity(entityType) ? entityType : null;
  const [editing, setEditing] = useState<{ rowId: string; field: string } | null>(null);
  const [focus, setFocus] = useState({ r: 0, c: 0 });
  const moved = useRef(false);
  const tableRef = useRef<HTMLTableElement>(null);
  useEffect(() => {
    if (!moved.current || editing) return;
    moved.current = false;
    tableRef.current?.querySelector<HTMLElement>(`[data-cell="${focus.r}:${focus.c}"]`)?.focus();
  }, [focus, editing]);

  const filtered = filters.length > 0 || search.trim() !== '';

  return (
    <div className="record-table">
      <header className="record-table__header">
        <div>
          <h1 className="page-header__title">{title}</h1>
          {records.isSuccess && <p className="record-table__count">{countLabel(total)}</p>}
        </div>
        <div className="record-table__actions">
          <Link
            className="button button--link"
            to={orgPath(organization.slug, `/trash?type=${entityType}`)}
          >
            {t('recordTable.trash')}
          </Link>
          {createButton}
        </div>
      </header>
      <div className="record-table__toolbar">
        <input
          type="search"
          className="record-table__search"
          aria-label={t('recordTable.search')}
          placeholder={t('recordTable.search')}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <FilterBar fields={fields} filters={filters} onChange={(f) => update({ f })} />
        <SortMenu fields={fields} sorts={sorts} onChange={(s) => update({ s })} />
        <ColumnMenu fields={fields} columns={columns} onChange={(c) => update({ c })} />
      </div>
      {records.isPending || meta.isPending ? (
        <p>{t('common.loading')}</p>
      ) : records.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : rows.length === 0 ? (
        <div className="record-table__empty">
          {filtered ? (
            <>
              <p>{t('recordTable.noMatches')}</p>
              {search && (
                <button
                  type="button"
                  className="button"
                  onClick={() => {
                    setDraft('');
                    update({ q: '' });
                  }}
                >
                  {t('recordTable.clearSearch')}
                </button>
              )}
              {filters.length > 0 && (
                <button type="button" className="button" onClick={() => update({ f: [] })}>
                  {t('recordTable.clearFilters')}
                </button>
              )}
            </>
          ) : (
            <>
              <p>{emptyText}</p>
              {createButton}
            </>
          )}
        </div>
      ) : (
        <div className="record-table__scroll">
          <table className="record-table__table" ref={tableRef}>
            <thead>
              <tr>
                {visible.map((field) => {
                  const sort = sorts.find((s) => s.field === field.name);
                  const width = widths[field.name] ?? field.width ?? undefined;
                  return (
                    <th
                      key={field.name}
                      scope="col"
                      style={width ? { width, minWidth: width } : undefined}
                      aria-sort={sort ? (sort.desc ? 'descending' : 'ascending') : 'none'}
                    >
                      {field.sortable ? (
                        <button
                          type="button"
                          className="record-table__sort"
                          onClick={() => update({ s: cycleSort(sorts, field.name) })}
                        >
                          {text(field.label_key)}
                          {sort && <span aria-hidden="true">{sort.desc ? ' ↓' : ' ↑'}</span>}
                        </button>
                      ) : (
                        text(field.label_key)
                      )}
                      <span
                        className="record-table__resize"
                        role="separator"
                        aria-orientation="vertical"
                        aria-label={t('recordTable.resize', { column: text(field.label_key) })}
                        onMouseDown={(event) => startResize(event, field.name)}
                      />
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody onKeyDown={onGridKey}>
              {rows.map((row, r) => (
                <tr key={row.id} className="record-table__row">
                  {visible.map((field, c) => {
                    const isEditing = editing?.rowId === row.id && editing.field === field.name;
                    const editable = c > 0 && canEditCell(field);
                    return (
                      <td
                        key={field.name}
                        data-cell={`${r}:${c}`}
                        tabIndex={focus.r === r && focus.c === c ? 0 : -1}
                        className={editable ? 'record-table__cell--editable' : undefined}
                        onClick={() => {
                          setFocus({ r, c });
                          if (isEditing) return;
                          if (editable) setEditing({ rowId: row.id, field: field.name });
                          else onOpen(row);
                        }}
                      >
                        {isEditing && recordEntity ? (
                          <FieldEditor
                            entity={recordEntity}
                            field={field}
                            row={row}
                            label={text(field.label_key)}
                            onDone={(result) => finishEdit(result, r, c)}
                          />
                        ) : c === 0 && rowHref ? (
                          // A link, so Ctrl/⌘-click opens the record in a new tab.
                          <Link
                            to={rowHref(row)}
                            tabIndex={-1}
                            onClick={(event) => event.stopPropagation()}
                          >
                            {renderCell(field, row)}
                          </Link>
                        ) : (
                          renderCell(field, row)
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          <div ref={sentinel} />
          {records.hasNextPage && (
            <button
              type="button"
              className="button record-table__more"
              disabled={records.isFetchingNextPage}
              onClick={() => void records.fetchNextPage()}
            >
              {t('recordTable.showMore')}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
