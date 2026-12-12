import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import { fetchTrash, type RestoreFailure, restoreRecords, type TrashItem } from '@/api/trash';
import { capitalize, entityLabel } from '@/components/records/entityLabels';
import { RestoreParentDialog } from '@/components/records/RestoreParentDialog';
import { PageHeader } from '@/components/shell/PageHeader';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { TableScroll } from '@/components/table/TableScroll';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

import './TrashPage.css';

interface ParentPrompt {
  item: TrashItem;
  parentLabel: string;
  parentName: string;
}

/** "Företag", "Kontaktperson", … from the registry label. */
function typeLabel(item: TrashItem): string {
  return capitalize(entityLabel(item.label_key, 'singular', item.entity_type));
}

// A plain signature: the generic TFunction is too deep for tsc against the full catalogue.
type Translate = (key: string, options?: Record<string, string>) => string;

function failureReason(failure: RestoreFailure, t: Translate) {
  if (failure.code === 'restore_conflict') {
    const field = failure.field_label_key ? t(failure.field_label_key) : (failure.field ?? '');
    return t('trash.conflict', { field: field.toLocaleLowerCase('sv-SE') });
  }
  if (failure.code === 'needs_parent_restore') return t('trash.reasonParent');
  return t('errors.forbidden');
}

/** Papperskorg: deleted records, newest first, restorable by row or in bulk. */
export function TrashPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canReadOwn = usePermission('trash.read_own');
  const canReadAll = usePermission('trash.read_all');
  const queryClient = useQueryClient();

  // ?type=company from a record table's 'Visa borttagna' (#38).
  const [searchParams] = useSearchParams();
  const [types, setTypes] = useState<string[]>(() => searchParams.getAll('type'));
  const [q, setQ] = useState('');
  const [deletedBy, setDeletedBy] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  const [failures, setFailures] = useState<Record<string, string>>({});
  const [prompt, setPrompt] = useState<ParentPrompt | null>(null);

  const queryKey = ['org', organization.slug, 'trash', { types, q, deletedBy }];
  const trash = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) =>
      fetchTrash(organization.slug, { types, q, deletedBy, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    enabled: canReadOwn,
  });

  const items = useMemo(() => trash.data?.pages.flatMap((page) => page.items) ?? [], [trash.data]);
  // Filter choices come from what is in the Papperskorg.
  const typeOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const item of items) {
      seen.set(item.entity_type, entityLabel(item.label_key, 'singular', item.entity_type));
    }
    for (const type of types) if (!seen.has(type)) seen.set(type, type);
    return [...seen.entries()];
  }, [items, types]);
  const deleters = useMemo(() => {
    const seen = new Map<string, string>();
    for (const item of items)
      if (item.deleted_by) seen.set(item.deleted_by.id, item.deleted_by.name);
    return [...seen.entries()];
  }, [items]);

  const formatter = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'short',
        timeStyle: 'short',
        timeZone: organization.time_zone,
      }),
    [organization.time_zone],
  );

  if (!canReadOwn) return <NotFoundPage />;

  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'trash'] });

  async function restore(group: TrashItem[], restoreParents?: boolean) {
    setNotice(null);
    const byType = new Map<string, TrashItem[]>();
    for (const item of group)
      byType.set(item.entity_type, [...(byType.get(item.entity_type) ?? []), item]);
    let restored = 0;
    const failed: Record<string, string> = {};
    for (const [entityType, rows] of byType) {
      const ids = rows.map((row) => row.id);
      try {
        const result = await restoreRecords(organization.slug, entityType, ids, restoreParents);
        restored += result.restored.length;
        for (const failure of result.failed)
          failed[failure.id] = failureReason(failure, t as unknown as Translate);
      } catch (error) {
        const [row] = rows;
        if (
          rows.length === 1 &&
          row &&
          error instanceof ApiError &&
          error.code === 'needs_parent_restore'
        ) {
          const parentType = String(error.details.parent_type ?? '');
          setPrompt({
            item: row,
            parentLabel: entityLabel(`entities.${parentType}`, 'singular', parentType),
            parentName: String(error.details.parent_name ?? ''),
          });
          continue;
        }
        if (rows.length === 1 && row && error instanceof ApiError) {
          failed[row.id] =
            error.code === 'restore_conflict'
              ? failureReason(
                  { id: row.id, code: error.code, ...error.details },
                  t as unknown as Translate,
                )
              : errorMessage(error);
          continue;
        }
        throw error;
      }
    }
    setFailures(failed);
    setSelected(new Set());
    const failedCount = Object.keys(failed).length;
    if (failedCount > 0) {
      setNotice(t('trash.partial', { restored, failed: failedCount }));
    } else if (restored > 0) {
      setNotice(t('trash.restoredCount', { count: restored }));
    }
    await refresh();
  }

  function toggle(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const selectedItems = items.filter((item) => selected.has(item.id));

  return (
    <>
      <PageHeader
        title={t('trash.title')}
        actions={
          selectedItems.length > 0 && (
            <button type="button" className="button" onClick={() => void restore(selectedItems)}>
              {t('trash.restoreSelected', { count: selectedItems.length })}
            </button>
          )
        }
      />

      <div className="trash__filters">
        <label>
          <span className="visually-hidden">{t('trash.search')}</span>
          <input
            type="search"
            placeholder={t('trash.search')}
            value={q}
            onChange={(event) => setQ(event.target.value)}
          />
        </label>
        <label>
          {t('trash.columns.type')}
          <select
            value={types[0] ?? ''}
            onChange={(event) => setTypes(event.target.value ? [event.target.value] : [])}
          >
            <option value="">{t('trash.allTypes')}</option>
            {typeOptions.map(([type, label]) => (
              <option key={type} value={type}>
                {capitalize(label)}
              </option>
            ))}
          </select>
        </label>
        {canReadAll && (
          <label>
            {t('trash.columns.deletedBy')}
            <select value={deletedBy} onChange={(event) => setDeletedBy(event.target.value)}>
              <option value="">{t('trash.anyone')}</option>
              {deleters.map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      {notice && (
        <p className="trash__notice" role="status">
          {notice}
        </p>
      )}

      {trash.isPending ? (
        <RouteSkeleton />
      ) : trash.isError ? (
        <p role="alert">
          {trash.error instanceof ApiError ? errorMessage(trash.error) : t('errors.generic')}
        </p>
      ) : items.length === 0 ? (
        <p className="trash__empty">{t('trash.empty')}</p>
      ) : (
        <TableScroll label={t('trash.title')}>
          <table className="trash__table">
            <thead>
              <tr>
                <th scope="col">
                  <span className="visually-hidden">{t('trash.select')}</span>
                </th>
                <th scope="col">{t('trash.columns.name')}</th>
                <th scope="col">{t('trash.columns.type')}</th>
                <th scope="col">{t('trash.columns.deletedBy')}</th>
                <th scope="col">{t('trash.columns.deletedAt')}</th>
                <th scope="col">
                  <span className="visually-hidden">{t('trash.actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    {!item.merged_into_id && (
                      <input
                        type="checkbox"
                        aria-label={t('trash.selectRow', { name: item.name })}
                        checked={selected.has(item.id)}
                        onChange={() => toggle(item.id)}
                      />
                    )}
                  </td>
                  <td>
                    {item.name}
                    {failures[item.id] && (
                      <span className="trash__failure" role="alert">
                        {failures[item.id]}
                      </span>
                    )}
                  </td>
                  <td>{typeLabel(item)}</td>
                  <td>
                    {item.deleted_by
                      ? item.deleted_by.active
                        ? item.deleted_by.name
                        : t('trash.inactive', { name: item.deleted_by.name })
                      : ''}
                  </td>
                  <td>
                    <time dateTime={item.deleted_at}>
                      {formatter.format(new Date(item.deleted_at))}
                    </time>
                  </td>
                  <td>
                    {item.merged_into_id ? (
                      // A merged record comes back by undoing the merge (#62/#63).
                      <span className="trash__merged">{t('trash.merged')}</span>
                    ) : (
                      <button
                        type="button"
                        className="button"
                        aria-label={t('trash.restoreRow', { name: item.name })}
                        onClick={() => void restore([item])}
                      >
                        {t('trash.restore')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      )}

      {trash.hasNextPage && (
        <button
          type="button"
          className="button trash__more"
          onClick={() => void trash.fetchNextPage()}
          disabled={trash.isFetchingNextPage}
        >
          {t('trash.loadMore')}
        </button>
      )}

      {prompt && (
        <RestoreParentDialog
          parentLabel={prompt.parentLabel}
          parentName={prompt.parentName}
          onCancel={() => setPrompt(null)}
          onBoth={() => {
            setPrompt(null);
            void restore([prompt.item], true);
          }}
          onOnlyThis={() => {
            setPrompt(null);
            void restore([prompt.item], false);
          }}
        />
      )}
    </>
  );
}
