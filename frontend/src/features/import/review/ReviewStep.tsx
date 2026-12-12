import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  analyzeImportBatch,
  bulkStagedRows,
  type ImportBatch,
  type ImportBatchDetail,
  type ImportEntity,
  type ImportShape,
  type ImportSource,
  type RowActionChoice,
  setStagedRowAction,
  type StagedRow,
  type StagedRowBulkAction,
  type StagedRowFilter,
  updateImportOptions,
  updateStagedRow,
} from '@/api/imports';
import { SHAPE_ENTITIES } from '@/features/import/mapping/autoMap';
import { fieldLabel } from '@/features/import/mapping/labels';
import { fetchTargets, importTargetsKey } from '@/features/import/mapping/targetsQuery';
import { importBatchKey, useImportBatchQuery } from '@/features/import/wizard/useImportBatch';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatCount } from '@/lib/format';

import { ActionCell } from './ActionCell';
import { cellText, reviewColumns } from './columns';
import { downloadCsv, errorReportCsv, errorReportLines, fetchRowsWithIssues } from './errorReport';
import { issueMessage, type RowPlace } from './issueLabels';
import { planSummaryText } from './planLabels';
import { RecordPicker } from './RecordPicker';
import { type LabeledColumn, ReviewGrid } from './ReviewGrid';
import { committableRows, FILTER_QUERY, type ReviewFilter, ReviewToolbar } from './ReviewToolbar';
import { RowDiff } from './RowDiff';
import { type PlanOptions, UpdatePolicySelect } from './UpdatePolicySelect';
import { invalidateStagedRows, useStagedRows } from './useStagedRows';

/** Poll the batch every this many ms while the worker plans it. */
const ANALYZE_POLL_MS = 1500;

function analyzeQueued(detail: ImportBatchDetail | undefined): boolean {
  const batch = detail?.batch;
  return batch?.status === 'draft' && batch.progress?.analyze === 'queued';
}

const ENTITY_LABELS = {
  company: 'imports.review.entities.company',
  contact: 'imports.review.entities.contact',
  deal: 'imports.review.entities.deal',
} as const satisfies Record<ImportEntity, string>;

interface ReviewStepProps {
  slug: string;
  batch: ImportBatch;
  readOnly: boolean;
  onBack: () => void;
  onCancel: () => void;
  onNext: () => void;
  /** Opened from a line of "Det här kommer att hända" (#60): those rows. */
  initialFilter?: ReviewFilter;
  initialEntity?: ImportEntity | null;
}

/** The entities the batch's sources stage, each shape's primary entity first. */
function entitiesOf(sources: readonly ImportSource[]): ImportEntity[] {
  const found: ImportEntity[] = [];
  for (const source of sources) {
    for (const entity of SHAPE_ENTITIES[source.shape]) {
      if (!found.includes(entity)) found.push(entity);
    }
  }
  return found;
}

/**
 * Step 3 "Granska" (#58): every staged row with its problems, fixed inline (the server
 * normalizes and validates each edit again, #54), excluded or kept, and a CSV error
 * report built in the browser. Rows with errors are never imported unless fixed or
 * excluded, so "Nästa: Importera" needs at least one committable row.
 */
export function ReviewStep({
  slug,
  batch,
  readOnly,
  onBack,
  onCancel,
  onNext,
  initialFilter = 'all',
  initialEntity = null,
}: ReviewStepProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const detail = useImportBatchQuery(slug, batch.id, true, (data) =>
    analyzeQueued(data) ? ANALYZE_POLL_MS : false,
  );
  const sources = useMemo(() => detail.data?.sources ?? [], [detail.data]);
  const counts = detail.data?.batch.counts;
  const shapes = useMemo(
    () => [...new Set(sources.map((source) => source.shape))] as ImportShape[],
    [sources],
  );
  const targets = useQuery({
    queryKey: importTargetsKey(slug, shapes),
    queryFn: () => fetchTargets(slug, shapes),
    enabled: shapes.length > 0,
  });
  const targetsByShape = useMemo(() => targets.data ?? {}, [targets.data]);
  const members = useMemo(
    () => Object.values(targetsByShape).find((item) => item)?.members ?? [],
    [targetsByShape],
  );
  // "Leadkälla för nya företag" (#274): only when a source can create companies.
  const leadSources = useMemo(() => {
    for (const item of Object.values(targetsByShape)) {
      const field = item?.entities
        .find((entry) => entry.entity === 'company')
        ?.fields.find((entry) => entry.field === 'lead_source');
      if (field) return field.options ?? [];
    }
    return undefined;
  }, [targetsByShape]);

  const entities = useMemo(() => {
    const staged = entitiesOf(sources);
    const byEntity = counts?.by_entity;
    return byEntity ? staged.filter((entity) => (byEntity[entity] ?? 0) > 0) : staged;
  }, [sources, counts]);
  const [chosenEntity, setChosenEntity] = useState<ImportEntity | null>(initialEntity);
  const entity = chosenEntity && entities.includes(chosenEntity) ? chosenEntity : entities[0];
  const [filter, setFilter] = useState<ReviewFilter>(initialFilter);
  const [sourceId, setSourceId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analyzeFailed, setAnalyzeFailed] = useState(false);
  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);
  const [pickerRow, setPickerRow] = useState<StagedRow | null>(null);
  const diffPanelId = useId();
  const status = detail.data?.batch.status;
  const queued = analyzeQueued(detail.data);
  const planned = status === 'planned';

  const rowFilter = useMemo<StagedRowFilter>(
    () => ({
      entity_type: entity,
      ...FILTER_QUERY[filter],
      source_id: sourceId || undefined,
    }),
    [entity, filter, sourceId],
  );
  const staged = useStagedRows(slug, batch.id, rowFilter);

  const sourceName = useMemo(() => {
    const names = new Map(
      sources.map((source) => [
        source.id,
        source.sheet_name
          ? t('imports.map.tabLabel', { file: source.file_name, sheet: source.sheet_name })
          : source.file_name,
      ]),
    );
    return (id: string) => names.get(id) ?? '';
  }, [sources, t]);

  const placeOf = useMemo(() => {
    const places = new Map<string, RowPlace>(
      sources.map((source) => [source.id, { file: source.file_name, sheet: source.sheet_name }]),
    );
    return (row: StagedRow) => places.get(row.source_id);
  }, [sources]);

  const columnsByEntity = useMemo(() => {
    const labeled = (forEntity: ImportEntity): LabeledColumn[] =>
      reviewColumns(sources, forEntity, targetsByShape).map((column) => ({
        ...column,
        label: fieldLabel(
          forEntity,
          column.target ?? { field: column.field, type: 'text', custom: false },
          t,
        ),
      }));
    return {
      company: labeled('company'),
      contact: labeled('contact'),
      deal: labeled('deal'),
    } satisfies Record<ImportEntity, LabeledColumn[]>;
  }, [sources, targetsByShape, t]);

  function failed(cause: unknown) {
    setError(cause instanceof ApiError ? errorMessage(cause) : t('errors.generic'));
  }

  const refreshCounts = useCallback(
    () => queryClient.invalidateQueries({ queryKey: importBatchKey(slug, batch.id) }),
    [queryClient, slug, batch.id],
  );

  /** "Analysera" (#59): plan every row; a large batch is planned by the worker. */
  const analyze = useCallback(async () => {
    setAnalyzing(true);
    setAnalyzeFailed(false);
    try {
      const result = await analyzeImportBatch(slug, batch.id);
      await refreshCounts();
      if (!result.queued) await invalidateStagedRows(queryClient, slug, batch.id);
    } catch {
      setAnalyzeFailed(true);
    } finally {
      setAnalyzing(false);
    }
  }, [slug, batch.id, queryClient, refreshCounts]);

  // Step 3 opens (or the mapping changed): analyse a draft at once.
  const started = useRef(false);
  const loadedStatus = detail.data ? status : undefined;
  useEffect(() => {
    if (started.current || readOnly || loadedStatus !== 'draft' || queued) return;
    started.current = true;
    void analyze();
  }, [loadedStatus, readOnly, queued, analyze]);

  // The worker finished: show the planned rows.
  const wasQueued = useRef(false);
  useEffect(() => {
    if (queued) wasQueued.current = true;
    else if (wasQueued.current) {
      wasQueued.current = false;
      void invalidateStagedRows(queryClient, slug, batch.id);
    }
  }, [queued, queryClient, slug, batch.id]);

  async function chooseAction(row: StagedRow, choice: RowActionChoice) {
    setError(null);
    try {
      staged.replaceRow(await setStagedRowAction(slug, batch.id, row.id, choice));
    } catch (cause) {
      failed(cause);
      throw cause;
    }
    // Another row's plan may depend on this one (a duplicate, a link): plan again.
    await analyze();
  }

  async function changeOptions(options: PlanOptions) {
    setError(null);
    try {
      await updateImportOptions(slug, batch.id, options);
    } catch (cause) {
      failed(cause);
      return;
    }
    await analyze();
  }

  function diffFieldLabel(row: StagedRow, field: string): string {
    const column = columnsByEntity[row.entity_type].find((item) => item.field === field);
    return column?.label ?? fieldLabel(row.entity_type, { field, type: 'text', custom: false }, t);
  }

  async function saveRow(row: StagedRow, patch: Parameters<typeof updateStagedRow>[3]) {
    setError(null);
    try {
      staged.replaceRow(await updateStagedRow(slug, batch.id, row.id, patch));
      void refreshCounts();
    } catch (cause) {
      failed(cause);
      throw cause;
    }
  }

  async function bulk(action: StagedRowBulkAction) {
    setBusy(true);
    setError(null);
    try {
      await bulkStagedRows(slug, batch.id, action);
      await Promise.all([refreshCounts(), invalidateStagedRows(queryClient, slug, batch.id)]);
    } catch (cause) {
      failed(cause);
    } finally {
      setBusy(false);
    }
  }

  async function downloadReport() {
    setBusy(true);
    setError(null);
    try {
      const positions = new Map(sources.map((source) => [source.id, source.position]));
      const rows = await fetchRowsWithIssues(slug, batch.id, (id) => positions.get(id) ?? 0);
      const column = (row: StagedRow, field: string) =>
        columnsByEntity[row.entity_type].find((item) => item.field === field);
      const lines = errorReportLines(rows, {
        source: (row) => sourceName(row.source_id),
        column: (row, field) =>
          field ? (column(row, field)?.label ?? field) : t('imports.review.report.wholeRow'),
        value: (row, field) => {
          const found = column(row, field);
          return found
            ? cellText(row, found, members)
            : String(row.issues.find((i) => i.field === field)?.input ?? row.values[field] ?? '');
        },
        problem: (row, index) => {
          const issue = row.issues[index];
          return issue ? issueMessage(issue, t) : '';
        },
      });
      const csv = errorReportCsv(
        [
          t('imports.review.report.row'),
          t('imports.review.report.source'),
          t('imports.review.report.column'),
          t('imports.review.report.value'),
          t('imports.review.report.problem'),
        ],
        lines,
      );
      downloadCsv(t('imports.review.report.fileName', { name: batch.name }), csv);
    } catch (cause) {
      failed(cause);
    } finally {
      setBusy(false);
    }
  }

  const loading = detail.isPending || (shapes.length > 0 && targets.isPending);
  const nothingStaged = counts !== undefined && counts.rows === 0;
  const canContinue = committableRows(counts) > 0 && planned;
  const columns = entity ? columnsByEntity[entity] : [];
  const analyzed = planned || staged.rows.some((row) => row.planned_action !== null);
  const expandedRow = staged.rows.find((row) => row.id === expandedRowId) ?? null;
  const plan = counts?.plan;

  let planStatus;
  if (analyzing || queued) {
    planStatus = (
      <p className="import-plan__status" role="status">
        {t(queued ? 'imports.review.plan.queued' : 'imports.review.plan.analyzing')}
      </p>
    );
  } else if (analyzeFailed || (status === 'draft' && !readOnly)) {
    planStatus = (
      <p className="import-plan__status" role={analyzeFailed ? 'alert' : 'status'}>
        {t(analyzeFailed ? 'imports.review.plan.failed' : 'imports.review.plan.stale')}{' '}
        <button type="button" className="button button--small" onClick={() => void analyze()}>
          {t('imports.review.plan.analyze')}
        </button>
      </p>
    );
  } else if (planned && plan) {
    const extra = [];
    if (plan.blocked > 0) {
      extra.push(
        t('imports.review.plan.blocked', {
          count: plan.blocked,
          formatted: formatCount(plan.blocked),
        }),
      );
    }
    if (plan.stubs > 0) {
      extra.push(
        t('imports.review.plan.stubs', { count: plan.stubs, formatted: formatCount(plan.stubs) }),
      );
    }
    planStatus = (
      <p className="import-plan__status" role="status">
        {[planSummaryText(plan, t, formatCount), ...extra].join(' · ')}
      </p>
    );
  }

  let body;
  if (loading) {
    body = (
      <p className="state" role="status">
        {t('imports.review.loading')}
      </p>
    );
  } else if (detail.isError || targets.isError) {
    body = <p role="alert">{t('imports.review.loadFailed')}</p>;
  } else if (nothingStaged || !entity) {
    body = <p className="import-review__empty">{t('imports.review.empty')}</p>;
  } else {
    body = (
      <>
        <UpdatePolicySelect
          options={detail.data?.batch.options}
          leadSources={leadSources}
          disabled={readOnly || analyzing || queued}
          onChange={(options) => void changeOptions(options)}
        />
        {planStatus}
        <ReviewToolbar
          counts={counts}
          planned={analyzed}
          filter={filter}
          onFilterChange={setFilter}
          readOnly={readOnly}
          busy={busy}
          onExcludeErrors={() => void bulk('exclude_errors')}
          onClearInvalid={() => void bulk('clear_invalid_optional')}
          onDownloadReport={() => void downloadReport()}
        />
        {(entities.length > 1 || sources.length > 1) && (
          <div className="import-review__scope">
            {entities.length > 1 && (
              <div
                role="group"
                aria-label={t('imports.review.entities.label')}
                className="import-review__chips"
              >
                {entities.map((item) => (
                  <button
                    key={item}
                    type="button"
                    className="import-review__chip"
                    aria-pressed={item === entity}
                    onClick={() => setChosenEntity(item)}
                  >
                    {t(ENTITY_LABELS[item])}
                  </button>
                ))}
              </div>
            )}
            {sources.length > 1 && (
              <label className="import-review__source-filter">
                {t('imports.review.sourceFilter')}{' '}
                <select value={sourceId} onChange={(event) => setSourceId(event.target.value)}>
                  <option value="">{t('imports.review.allSources')}</option>
                  {sources.map((source) => (
                    <option key={source.id} value={source.id}>
                      {sourceName(source.id)}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
        )}
        {staged.isPending ? (
          <p className="state" role="status">
            {t('imports.review.loading')}
          </p>
        ) : staged.isError ? (
          <p role="alert">{t('imports.review.loadFailed')}</p>
        ) : staged.rows.length === 0 ? (
          <p className="import-review__empty">{t('imports.review.noMatches')}</p>
        ) : (
          <ReviewGrid
            caption={t('imports.review.gridLabel', { entity: t(ENTITY_LABELS[entity]) })}
            rows={staged.rows}
            columns={columns}
            members={members}
            sourceLabel={sources.length > 1 ? (row) => sourceName(row.source_id) : null}
            readOnly={readOnly}
            hasNextPage={staged.hasNextPage}
            isFetchingNextPage={staged.isFetchingNextPage}
            fetchNextPage={staged.fetchNextPage}
            onSave={(row, field, text) => saveRow(row, { values: { [field]: text } })}
            onToggleExcluded={(row) =>
              void saveRow(row, { excluded: row.status !== 'excluded' }).catch(() => undefined)
            }
            place={placeOf}
            plan={
              analyzed
                ? {
                    label: t('imports.review.columns.plan'),
                    render: (row) => (
                      <ActionCell
                        key="plan"
                        slug={slug}
                        row={row}
                        here={placeOf(row)}
                        readOnly={readOnly || analyzing || queued}
                        expanded={expandedRowId === row.id}
                        diffPanelId={diffPanelId}
                        onToggleDiff={() =>
                          setExpandedRowId((current) => (current === row.id ? null : row.id))
                        }
                        onChoose={(choice) => chooseAction(row, choice)}
                        onPickRecord={() => setPickerRow(row)}
                      />
                    ),
                  }
                : null
            }
          />
        )}
        {expandedRow && (
          <section
            id={diffPanelId}
            className="import-diff__panel"
            aria-label={t('imports.review.action.diffCaption', {
              name: expandedRow.match_record?.name ?? '',
            })}
          >
            <h3>
              {t('imports.review.action.diffCaption', {
                name: expandedRow.match_record?.name ?? '',
              })}
            </h3>
            <RowDiff
              slug={slug}
              batchId={batch.id}
              row={expandedRow}
              fieldLabel={(field) => diffFieldLabel(expandedRow, field)}
            />
          </section>
        )}
        {pickerRow && (
          <RecordPicker
            slug={slug}
            entity={pickerRow.entity_type}
            onCancel={() => setPickerRow(null)}
            onPick={(record) => {
              const row = pickerRow;
              setPickerRow(null);
              void chooseAction(row, { action: 'update', record_id: record.id }).catch(
                () => undefined,
              );
            }}
          />
        )}
      </>
    );
  }

  return (
    <section className="import-step import-review" aria-labelledby="import-review-heading">
      <h2 id="import-review-heading">{t('imports.wizard.steps.review')}</h2>
      <p>{t('imports.review.intro')}</p>
      {error && (
        <p className="import-review__error" role="alert">
          {error}
        </p>
      )}
      {body}
      <div className="import-upload__actions">
        <button type="button" className="button" onClick={onBack}>
          {t('imports.wizard.back')}
        </button>
        <button type="button" className="button" onClick={onCancel}>
          {t('imports.upload.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={!canContinue || readOnly}
          onClick={onNext}
        >
          {t('imports.review.next')}
        </button>
      </div>
    </section>
  );
}
