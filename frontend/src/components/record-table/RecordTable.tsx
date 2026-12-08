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

import { type EntityField, fieldLabelText, useEntityFields } from '@/api/meta';
import { BULK_MAX } from '@/api/bulk';
import { isInlineEntity } from '@/api/patchRecord';
import { type RecordRow, useRecords } from '@/api/records';
import { type SavedView, useViews } from '@/api/views';
import { type EditorDone, FieldEditor, isEditableField } from '@/components/fields/FieldEditor';
import { BulkActionBar } from '@/components/record-table/BulkActionBar';
import { useBulkSelection } from '@/components/record-table/useBulkSelection';
import { ExportDialog } from '@/features/export/ExportDialog';
import { useViewExportRequests } from '@/features/export/viewExportRequests';
import { cycleSort, type FilterItem, type SortItem } from '@/lib/filters';
import {
  configOf,
  differs,
  isDirty,
  type Layout as ViewLayout,
  sanitizeConfig,
  stateOf,
  type TableState,
  widthsOf,
  withOverrides,
} from '@/features/views/viewConfig';
import { ViewSwitcher } from '@/features/views/ViewSwitcher';
import { useSession } from '@/lib/session';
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

/** The table and the board layout (#45). */
const LAYOUTS: readonly ViewLayout[] = ['table', 'kanban'];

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

function loadLastView(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function saveLastView(key: string, id: string): void {
  try {
    window.localStorage.setItem(key, id);
  } catch {
    // Private mode: the system view is the fallback.
  }
}

function saveLayout(key: string, layout: Layout): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(layout));
  } catch {
    // Private mode or a full storage: the layout lives in the URL anyway.
  }
}

/** What the alternative board layout gets from the table: search, filters and its state. */
export interface BoardProps {
  search: string;
  filters: FilterItem[];
  pipelineId: string | null;
  showClosed: boolean;
  onPipelineChange: (id: string | null) => void;
  onShowClosedChange: (show: boolean) => void;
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
  /** More next to "Inga företag ännu." (e.g. "Har du kunder i Excel? Importera dem"). */
  emptyAction?: ReactNode;
  onOpen: (row: RecordRow) => void;
  /** The record page's URL: the name cell becomes a link (Ctrl/⌘-click: new tab). */
  rowHref?: (row: RecordRow) => string;
  /** Actions at the end of each row, e.g. **Skriv e-post** on contacts (#75). */
  rowActions?: (row: RecordRow) => ReactNode;
  /**
   * A board layout (the deals kanban, #45): a `Tabell` / `Kanban` toggle, and in kanban
   * the board replaces the table; search, filters and saved views stay shared.
   */
  board?: (props: BoardProps) => ReactNode;
  /** An extra class for a row, e.g. overdue obligations (#50). */
  rowClassName?: (row: RecordRow) => string | undefined;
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
  emptyAction,
  onOpen,
  rowHref,
  rowActions,
  board,
  rowClassName,
}: RecordTableProps) {
  const { t } = useTranslation();
  const text = useText();
  const { organization } = useOrg();
  const meta = useEntityFields(entityType);
  const [params, setParams] = useSearchParams();
  const key = storageKey(organization.slug, entityType);
  const stored = useMemo(() => loadLayout(key), [key]);

  // Saved views (#43): the URL's `view`, else the last used one, else the system view.
  const session = useSession();
  const views = useViews(entityType);
  const viewList = views.data ?? [];
  const lastKey = `crm.view.${organization.slug}.${session.data?.user.id ?? 'anon'}.${entityType}`;
  const requested = params.get('view') ?? loadLastView(lastKey);
  const current: SavedView | undefined =
    viewList.find((v) => v.id === requested) ?? viewList.find((v) => v.is_system) ?? viewList[0];
  const metaFields = meta.data?.fields;
  const sanitized = useMemo(
    () => (current && metaFields ? sanitizeConfig(current.config, metaFields) : null),
    [current, metaFields],
  );
  // Without views (none seeded yet, or not loaded): the last layout from localStorage.
  const base: TableState = sanitized
    ? stateOf(sanitized.config, defaultColumns)
    : {
        search: '',
        filters: [],
        sorts: stored.sorts ?? [],
        columns: stored.columns ?? defaultColumns,
        layout: 'table',
        pipelineId: null,
        showClosed: false,
      };
  const state = withOverrides(base, params);
  const kanban = Boolean(board) && state.layout === 'kanban';
  const search = state.search;
  const filters = state.filters;
  const sorts = state.sorts;
  const columns = state.columns.filter((c) => !hiddenColumns.includes(c));
  const dirty = sanitized ? isDirty(base, state) : false;
  const [widths, setWidths] = useState<Record<string, number>>(stored.widths ?? {});
  const [draft, setDraft] = useState(search);
  const searchRef = useRef<HTMLInputElement>(null);

  // `/` focuses the search (#51) unless the user is typing somewhere.
  useEffect(() => {
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (
        target?.isContentEditable ||
        ['INPUT', 'TEXTAREA', 'SELECT'].includes(target?.tagName ?? '')
      ) {
        return;
      }
      event.preventDefault();
      searchRef.current?.focus();
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  // A newly chosen view brings its search and column widths (adjusted while rendering).
  const viewKey = sanitized && current ? current.id : '';
  const [shownView, setShownView] = useState(viewKey);
  if (shownView !== viewKey) {
    setShownView(viewKey);
    if (sanitized) {
      setWidths((previous) => ({ ...previous, ...widthsOf(sanitized.config) }));
      setDraft(search);
    }
  }

  function selectView(view: SavedView) {
    saveLastView(lastKey, view.id);
    setParams(new URLSearchParams({ view: view.id }));
  }

  function resetView() {
    setParams((now) => {
      const next = new URLSearchParams(now);
      for (const key of ['q', 'f', 's', 'c', 'layout', 'pipeline', 'closed']) next.delete(key);
      return next;
    });
    setDraft(base.search);
  }

  useEffect(() => {
    saveLayout(key, { columns, sorts, widths });
  }, [key, columns.join(','), JSON.stringify(sorts), JSON.stringify(widths)]); // eslint-disable-line react-hooks/exhaustive-deps

  // Search is debounced 250 ms before it reaches the URL and the server.
  useEffect(() => {
    if (draft === search) return;
    const timer = setTimeout(() => update({ q: draft }), 250);
    return () => clearTimeout(timer);
  }, [draft]); // eslint-disable-line react-hooks/exhaustive-deps

  // Only what differs from the view goes into the URL, so a clean view has no overrides.
  function update(changes: {
    q?: string;
    f?: FilterItem[];
    s?: SortItem[];
    c?: string[];
    layout?: ViewLayout;
    pipeline?: string | null;
    closed?: boolean;
  }) {
    setParams(
      (now) => {
        const next = new URLSearchParams(now);
        const was = withOverrides(base, now);
        const merged: TableState = {
          search: changes.q ?? was.search,
          filters: changes.f ?? was.filters,
          sorts: changes.s ?? was.sorts,
          columns: changes.c ?? was.columns,
          layout: changes.layout ?? was.layout,
          pipelineId: changes.pipeline !== undefined ? changes.pipeline : was.pipelineId,
          showClosed: changes.closed ?? was.showClosed,
        };
        const diff = differs(base, merged);
        if (diff.q) next.set('q', merged.search);
        else next.delete('q');
        if (diff.f) next.set('f', JSON.stringify(merged.filters));
        else next.delete('f');
        if (diff.s) {
          next.set('s', merged.sorts.map((s) => `${s.field}:${s.desc ? 'desc' : 'asc'}`).join(','));
        } else next.delete('s');
        if (diff.c) next.set('c', merged.columns.join(','));
        else next.delete('c');
        if (diff.layout) next.set('layout', merged.layout);
        else next.delete('layout');
        if (diff.pipeline) next.set('pipeline', merged.pipelineId ?? '');
        else next.delete('pipeline');
        if (diff.closed) next.set('closed', merged.showClosed ? '1' : '0');
        else next.delete('closed');
        return next;
      },
      { replace: true },
    );
  }

  const records = useRecords(
    entityType,
    { search, filters, sorts },
    !views.isPending && !meta.isPending && !kanban,
  );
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
  const recordEntity = isInlineEntity(entityType) ? entityType : null;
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

  // Bulk selection (#44): ticked rows, or every row the search and filters match.
  const canSelect = canEdit && recordEntity !== null && !kanban;
  const bulk = useBulkSelection(rows, total, search, filters, canSelect);

  // "Exportera" (#64): the view as the user sees it; ticked rows can be exported alone.
  const canExport = usePermission('export');
  const [exporting, setExporting] = useState<'view' | 'selected' | null>(null);
  useViewExportRequests(() => setExporting('view'), canExport && !kanban);
  const selectedIds =
    bulk.count > 0 && 'ids' in bulk.selection ? (bulk.selection.ids as string[]) : null;

  return (
    <div className="record-table">
      <header className="record-table__header">
        <div>
          <h1 className="page-header__title">{title}</h1>
          {records.isSuccess && !kanban && (
            <p className="record-table__count">{countLabel(total)}</p>
          )}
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
        {current && (
          <ViewSwitcher
            objectType={entityType}
            views={viewList}
            current={current}
            dirty={dirty}
            currentConfig={() => configOf(state, widths, current.config)}
            onSelect={selectView}
            onReset={resetView}
          />
        )}
        <input
          ref={searchRef}
          type="search"
          className="record-table__search"
          aria-label={t('recordTable.search')}
          placeholder={t('recordTable.search')}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <FilterBar fields={fields} filters={filters} onChange={(f) => update({ f })} />
        {!kanban && (
          <>
            <SortMenu fields={fields} sorts={sorts} onChange={(s) => update({ s })} />
            <ColumnMenu fields={fields} columns={columns} onChange={(c) => update({ c })} />
            {canExport && (
              <button type="button" className="button" onClick={() => setExporting('view')}>
                {t('export.open')}
              </button>
            )}
          </>
        )}
        {board && (
          <div className="record-table__layout" role="group" aria-label={t('recordTable.layout')}>
            {LAYOUTS.map((layout) => (
              <button
                key={layout}
                type="button"
                className="button"
                aria-pressed={state.layout === layout}
                onClick={() => update({ layout })}
              >
                {layout === 'table' ? t('recordTable.layoutTable') : t('recordTable.layoutKanban')}
              </button>
            ))}
          </div>
        )}
      </div>
      {sanitized?.dropped && (
        <p className="views__notice" role="status">
          {t('views.stale')}
        </p>
      )}
      {kanban && board ? (
        meta.isPending || views.isPending ? (
          <p>{t('common.loading')}</p>
        ) : (
          board({
            search,
            filters,
            pipelineId: state.pipelineId,
            showClosed: state.showClosed,
            onPipelineChange: (pipeline) => update({ pipeline }),
            onShowClosedChange: (closed) => update({ closed }),
          })
        )
      ) : records.isPending || meta.isPending ? (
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
              {emptyAction && <div className="record-table__empty-action">{emptyAction}</div>}
            </>
          )}
        </div>
      ) : (
        <div className="record-table__scroll">
          {canSelect && bulk.pageSelected && total > rows.length && (
            <p className="bulk-banner" role="status">
              {bulk.allMatching ? (
                t('bulk.allMatchingSelected', { count: total })
              ) : total <= BULK_MAX ? (
                <button
                  type="button"
                  className="button button--link"
                  onClick={bulk.selectAllMatching}
                >
                  {t('bulk.selectAllMatching', { count: total })}
                </button>
              ) : (
                t('bulk.tooMany', { max: BULK_MAX })
              )}
            </p>
          )}
          {canSelect && recordEntity && bulk.count > 0 && (
            <BulkActionBar
              entity={recordEntity}
              count={bulk.count}
              selection={bulk.selection}
              pipelineIds={bulk.pipelineIds}
              onClear={bulk.clear}
              onExport={canExport ? () => setExporting('selected') : undefined}
            />
          )}
          <table className="record-table__table" ref={tableRef}>
            <thead>
              <tr>
                {canSelect && (
                  <th scope="col" className="record-table__select">
                    <input
                      type="checkbox"
                      aria-label={t('bulk.selectPage')}
                      checked={bulk.pageSelected}
                      onChange={bulk.togglePage}
                    />
                  </th>
                )}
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
                          {fieldLabelText(field, text)}
                          {sort && <span aria-hidden="true">{sort.desc ? ' ↓' : ' ↑'}</span>}
                        </button>
                      ) : (
                        fieldLabelText(field, text)
                      )}
                      <span
                        className="record-table__resize"
                        role="separator"
                        aria-orientation="vertical"
                        aria-label={t('recordTable.resize', {
                          column: fieldLabelText(field, text),
                        })}
                        onMouseDown={(event) => startResize(event, field.name)}
                      />
                    </th>
                  );
                })}
                {rowActions && (
                  <th scope="col" className="record-table__row-actions">
                    <span className="visually-hidden">{t('recordTable.rowActions')}</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody onKeyDown={onGridKey}>
              {rows.map((row, r) => (
                <tr
                  key={row.id}
                  className={['record-table__row', rowClassName?.(row)].filter(Boolean).join(' ')}
                >
                  {canSelect && (
                    <td className="record-table__select">
                      <input
                        type="checkbox"
                        aria-label={t('bulk.selectRow', {
                          name: String(row.name ?? row.display_name ?? row.id),
                        })}
                        checked={bulk.isSelected(row.id)}
                        onChange={() => bulk.toggleRow(row.id)}
                      />
                    </td>
                  )}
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
                            label={fieldLabelText(field, text)}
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
                  {rowActions && <td className="record-table__row-actions">{rowActions(row)}</td>}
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
      {exporting && (
        <ExportDialog
          entityType={entityType}
          title={title}
          viewName={current && !current.is_system ? current.name : null}
          search={search}
          filters={filters}
          sorts={sorts}
          columns={columns}
          fields={fields}
          hiddenColumns={hiddenColumns}
          total={total}
          selectedIds={exporting === 'selected' ? selectedIds : null}
          onClose={() => setExporting(null)}
        />
      )}
    </div>
  );
}
