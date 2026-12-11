import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router';

import {
  fetchStagedRows,
  type ImportBatch,
  type ImportSource,
  type StagedRow,
  type StagedRowFilter,
  startImportCommit,
} from '@/api/imports';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { COMMIT_POLL_MS } from '@/features/import/commit/CommitStep';
import { failureText, resultLines, skipText } from '@/features/import/commit/commitLabels';
import {
  ACTION_LABELS,
  entityList,
  historyStatus,
  mayManage,
  personName,
  ROW_STATUS_LABELS,
} from '@/features/import/history/historyLabels';
import { StatusChip } from '@/features/import/history/StatusChip';
import { UndoButton } from '@/features/import/history/UndoButton';
import { recordHref } from '@/features/import/review/planLabels';
import { importBatchKey, useImportBatchQuery } from '@/features/import/wizard/useImportBatch';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatCount, formatDateTime } from '@/lib/format';
import { useSession } from '@/lib/session';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import { importHistoryKey } from './ImportHistoryPage';

import '@/features/import/import.css';

const RUNNING = new Set(['committing', 'undoing']);
const ROW_PAGE = 50;

const POLICY_LABELS = {
  fill_empty: 'imports.review.plan.fillEmpty',
  overwrite: 'imports.review.plan.overwrite',
} as const;

const STATUS_FILTERS = ['committed', 'failed', 'skipped', 'excluded', 'error'] as const;
const ACTION_FILTERS = ['create', 'update', 'skip'] as const;

/**
 * `/o/:orgSlug/importera/historik/:batchId` (#61): who imported what from which files,
 * with which options and result; every row with what happened to it; "Fortsätt import",
 * "Fortsätt granska" and "Ångra import" for the importer or an org admin.
 */
export function ImportBatchDetailPage() {
  const { t } = useTranslation();
  const { batchId = '' } = useParams();
  const { organization } = useOrg();
  const slug = organization.slug;
  const allowed = usePermission('import');
  const isAdmin = usePermission('org.settings.update');
  const session = useSession();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const detail = useImportBatchQuery(slug, batchId, allowed, (data) =>
    data && RUNNING.has(data.batch.status) ? COMMIT_POLL_MS : false,
  );
  const historyLink = orgPath(slug, '/importera/historik');
  const breadcrumbs = [{ label: t('imports.history.title'), to: historyLink }];

  if (!allowed) {
    return (
      <>
        <PageHeader title={t('imports.history.title')} />
        <section className="state">
          <p role="alert">{t('imports.wizard.noPermission')}</p>
        </section>
      </>
    );
  }
  if (detail.isPending) return <RouteSkeleton />;
  if (detail.isError) {
    const notFound = detail.error instanceof ApiError && detail.error.status === 404;
    return (
      <>
        <PageHeader title={t('imports.history.title')} />
        <section className="state">
          <p role="alert">{notFound ? t('imports.wizard.notFound') : t('errors.generic')}</p>
          <Link to={historyLink}>{t('imports.history.back')}</Link>
        </section>
      </>
    );
  }

  const { batch, sources } = detail.data;
  const manage = mayManage(batch, session.data?.user.id, isAdmin);
  const status = historyStatus(batch);

  async function refresh() {
    await queryClient.invalidateQueries({ queryKey: importBatchKey(slug, batchId) });
    await queryClient.invalidateQueries({ queryKey: importHistoryKey(slug) });
  }

  async function resume() {
    setBusy(true);
    setError(null);
    try {
      await startImportCommit(slug, batchId, true);
      await refresh();
    } catch (failure) {
      setError(failure instanceof ApiError ? errorMessage(failure) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  const result = batch.counts?.result;
  const undo = batch.counts?.undo;
  const undoProgress = batch.progress?.undo;

  return (
    <>
      <PageHeader title={batch.name} breadcrumbs={breadcrumbs} />
      <section className="import-history__detail" aria-label={t('imports.history.detail.summary')}>
        <p>
          <StatusChip batch={batch} />
        </p>
        <dl className="import-history__facts">
          <dt>{t('imports.history.columns.by')}</dt>
          <dd>{personName(batch.created_by, t)}</dd>
          <dt>{t('imports.history.detail.createdAt')}</dt>
          <dd>{formatDateTime(batch.created_at)}</dd>
          {batch.committed_at && (
            <>
              <dt>{t('imports.history.detail.committedAt')}</dt>
              <dd>{formatDateTime(batch.committed_at)}</dd>
            </>
          )}
          <dt>{t('imports.history.detail.sources')}</dt>
          <dd>
            <ul className="import-history__sources">
              {sources.map((source) => (
                <li key={source.id}>{sourceName(source, t)}</li>
              ))}
            </ul>
          </dd>
          <dt>{t('imports.history.detail.updatePolicy')}</dt>
          <dd>{t(POLICY_LABELS[batch.options?.update_policy ?? 'fill_empty'])}</dd>
          <dt>{t('imports.review.plan.createMissing')}</dt>
          <dd>{yesNo(batch.options?.create_missing_companies !== false, t)}</dd>
          <dt>{t('imports.review.plan.restoreDeleted')}</dt>
          <dd>{yesNo(batch.options?.restore_deleted !== false, t)}</dd>
        </dl>

        {result && (
          <ul className="import-commit__lines" aria-label={t('imports.history.columns.result')}>
            {resultLines(result, t).map((line) => (
              <li key={line}>{line}</li>
            ))}
            {result.failed > 0 && (
              <li>
                {t('imports.commit.done.failed', {
                  count: result.failed,
                  formatted: formatCount(result.failed),
                })}
              </li>
            )}
          </ul>
        )}

        {batch.status === 'undoing' && undoProgress && (
          <p role="status">
            {t('imports.history.undo.progress', {
              done: formatCount(undoProgress.done),
              total: formatCount(undoProgress.total),
            })}
          </p>
        )}
        {batch.status === 'undone' && <UndoSummary batch={batch} undone={undo} />}

        <div className="import-upload__actions">
          {status === 'paused' && manage && (
            <button
              type="button"
              className="button button--primary"
              disabled={busy}
              onClick={() => void resume()}
            >
              {t('imports.commit.progress.resume')}
            </button>
          )}
          {status === 'draft' && manage && (
            <Link
              className="button button--primary"
              to={`${orgPath(slug, '/importera')}?batch=${encodeURIComponent(batch.id)}&steg=granska`}
            >
              {t('imports.history.detail.continueReview')}
            </Link>
          )}
          <UndoButton slug={slug} batch={batch} allowed={manage} onStarted={() => void refresh()} />
        </div>
        {error && <p role="alert">{error}</p>}
      </section>

      <BatchRows slug={slug} batch={batch} sources={sources} />
    </>
  );
}

function sourceName(source: Pick<ImportSource, 'file_name' | 'sheet_name'>, t: TFunction): string {
  return source.sheet_name
    ? t('imports.map.tabLabel', { file: source.file_name, sheet: source.sheet_name })
    : source.file_name;
}

function yesNo(value: boolean, t: TFunction): string {
  return value ? t('imports.history.detail.yes') : t('imports.history.detail.no');
}

/** "Ångrades av Anna Ek 2026-12-08 14:05", then what the undo did and kept. */
function UndoSummary({
  batch,
  undone,
}: {
  batch: ImportBatch;
  undone: NonNullable<ImportBatch['counts']>['undo'];
}) {
  const { t } = useTranslation();
  const deleted = entityList(undone?.deleted, t);
  const reverted = entityList(undone?.reverted, t);
  const kept = undone?.kept_count ?? 0;
  const fields = undone?.fields_kept_count ?? 0;
  return (
    <div className="import-history__undone">
      <p>
        {t('imports.history.undo.undoneBy', {
          name: personName(batch.undone_by, t),
          date: batch.undone_at ? formatDateTime(batch.undone_at) : '',
        })}
      </p>
      <ul className="import-commit__lines">
        {deleted && <li>{t('imports.history.undo.result.deleted', { list: deleted })}</li>}
        {reverted && <li>{t('imports.history.undo.result.reverted', { list: reverted })}</li>}
        {kept > 0 && (
          <li>
            {t('imports.history.undo.result.kept', { count: kept, formatted: formatCount(kept) })}
          </li>
        )}
        {fields > 0 && (
          <li>
            {t('imports.history.undo.result.fieldsKept', {
              count: fields,
              formatted: formatCount(fields),
            })}
          </li>
        )}
      </ul>
    </div>
  );
}

function cellText(row: StagedRow): string {
  return Object.values(row.values)
    .filter((value) => value !== null && value !== '')
    .slice(0, 3)
    .map(String)
    .join(', ');
}

/** The rows: Rad, Källa, Åtgärd, Post, Status, Meddelande, by status and action. */
function BatchRows({
  slug,
  batch,
  sources,
}: {
  slug: string;
  batch: ImportBatch;
  sources: ImportSource[];
}) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<StagedRowFilter>({});
  const headingId = useId();
  const statusId = useId();
  const actionId = useId();
  const rows = useInfiniteQuery({
    queryKey: ['org', slug, 'imports', batch.id, 'history-rows', filter, batch.status],
    queryFn: ({ pageParam }) => fetchStagedRows(slug, batch.id, filter, pageParam, ROW_PAGE),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next,
  });
  const fileOf = new Map(sources.map((source) => [source.id, sourceName(source, t)]));
  const purged = !!batch.data_purged_at;
  const items = rows.data?.pages.flatMap((page) => page.rows) ?? [];

  return (
    <section className="import-history__rows" aria-labelledby={headingId}>
      <h2 id={headingId}>{t('imports.history.detail.rows')}</h2>
      <div className="import-history__filters">
        <label htmlFor={statusId}>{t('imports.history.columns.status')}</label>
        <select
          id={statusId}
          value={filter.status ?? ''}
          onChange={(event) =>
            setFilter({
              ...filter,
              status: (event.target.value || undefined) as StagedRowFilter['status'],
            })
          }
        >
          <option value="">{t('imports.history.detail.all')}</option>
          {STATUS_FILTERS.map((value) => (
            <option key={value} value={value}>
              {t(ROW_STATUS_LABELS[value])}
            </option>
          ))}
        </select>
        <label htmlFor={actionId}>{t('imports.history.detail.columns.action')}</label>
        <select
          id={actionId}
          value={filter.action ?? ''}
          onChange={(event) =>
            setFilter({
              ...filter,
              action: (event.target.value || undefined) as StagedRowFilter['action'],
            })
          }
        >
          <option value="">{t('imports.history.detail.all')}</option>
          {ACTION_FILTERS.map((value) => (
            <option key={value} value={value}>
              {t(ACTION_LABELS[value])}
            </option>
          ))}
        </select>
      </div>
      {rows.isPending ? (
        <p role="status">{t('common.loading')}</p>
      ) : rows.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : items.length === 0 ? (
        <p>{t('imports.history.detail.noRows')}</p>
      ) : (
        <table className="import-history__table">
          <thead>
            <tr>
              <th scope="col">{t('imports.history.detail.columns.row')}</th>
              <th scope="col">{t('imports.history.detail.columns.source')}</th>
              <th scope="col">{t('imports.history.detail.columns.values')}</th>
              <th scope="col">{t('imports.history.detail.columns.action')}</th>
              <th scope="col">{t('imports.history.detail.columns.record')}</th>
              <th scope="col">{t('imports.history.columns.status')}</th>
              <th scope="col">{t('imports.history.detail.columns.message')}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((row) => (
              <tr key={row.id}>
                <td>{row.source_row_number}</td>
                <td>{fileOf.get(row.source_id) ?? ''}</td>
                <td>{purged ? t('imports.history.detail.purged') : cellText(row)}</td>
                <td>{row.planned_action ? t(ACTION_LABELS[row.planned_action]) : ''}</td>
                <td>
                  {row.result_record ? (
                    <>
                      <Link to={recordHref(slug, row.entity_type, row.result_record.id)}>
                        {row.result_record.name}
                      </Link>
                      {row.result_record.deleted && <> {t('imports.history.detail.inTrash')}</>}
                    </>
                  ) : null}
                </td>
                <td>{t(ROW_STATUS_LABELS[row.status])}</td>
                <td>
                  {row.status === 'failed'
                    ? failureText(row.error_code, t)
                    : row.status === 'skipped'
                      ? (skipText(row.error_code, t) ?? '')
                      : row.status === 'error'
                        ? t('imports.history.detail.rowErrors', {
                            count: row.issues.length,
                            formatted: formatCount(row.issues.length),
                          })
                        : ''}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {rows.hasNextPage && (
        <button
          type="button"
          className="button import-history__more"
          onClick={() => void rows.fetchNextPage()}
          disabled={rows.isFetchingNextPage}
        >
          {t('imports.history.loadMore')}
        </button>
      )}
    </section>
  );
}
