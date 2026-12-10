import { useQuery } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  acknowledgePersonalIdColumns,
  fetchImportTargets,
  type ImportBatch,
  type ImportShape,
  type ImportTargets,
  type PersonalIdAcknowledgement,
} from '@/api/imports';
import type { SourceDraft } from '@/features/import/wizard/sources';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatCount } from '@/lib/format';
import { usePermission } from '@/org/usePermission';

import { IGNORE, mappingProblems } from './autoMap';
import { REQUIRED_MESSAGES, targetLabel } from './labels';
import { PersonalIdGuardDialog } from './PersonalIdGuardDialog';
import { SourceMappingTab } from './SourceMappingTab';
import {
  columnKey,
  initialMapping,
  personalIdColumns,
  sameHeaders,
  type SourceMapping,
} from './sourceMapping';
import { type StageProgress, stageSources } from './stageRows';

export type Mappings = Record<string, SourceMapping>;

export function importTargetsKey(slug: string, shapes: readonly ImportShape[]) {
  return ['imports', slug, 'targets', ...shapes] as const;
}

interface Flagged {
  key: string;
  column: number;
}

interface MappingStepProps {
  slug: string;
  batch: ImportBatch;
  sources: readonly SourceDraft[];
  mappings: Mappings;
  readOnly: boolean;
  onMappingsChange: (mappings: Mappings) => void;
  onBatchChange: (batch: ImportBatch) => void;
  onBack: () => void;
  onCancel: () => void;
  onStaged: () => void;
}

type TargetsByShape = Partial<Record<ImportShape, ImportTargets>>;

const NO_TARGETS: TargetsByShape = {};

/** The targets of every shape in the batch, in one query (usually just one shape). */
async function fetchTargets(slug: string, shapes: readonly ImportShape[]): Promise<TargetsByShape> {
  const found: TargetsByShape = {};
  for (const targets of await Promise.all(shapes.map((shape) => fetchImportTargets(slug, shape)))) {
    found[targets.shape] = targets;
  }
  return found;
}

// A plain signature: the generic TFunction is too deep for tsc against the full catalogue.
type Translate = (key: 'imports.map.tabLabel', options: { file: string; sheet: string }) => string;

function sourceName(source: SourceDraft, t: Translate): string {
  return source.sheetName
    ? t('imports.map.tabLabel', { file: source.fileName, sheet: source.sheetName })
    : source.fileName;
}

export function MappingStep({
  slug,
  batch,
  sources,
  mappings,
  readOnly,
  onMappingsChange,
  onBatchChange,
  onBack,
  onCancel,
  onStaged,
}: MappingStepProps) {
  const { t } = useTranslation();
  const isAdmin = usePermission('org.settings.update');
  const idPrefix = useId();
  const shapes = [...new Set(sources.map((source) => source.shape))].sort();
  const targetsQuery = useQuery({
    queryKey: importTargetsKey(slug, shapes),
    queryFn: () => fetchTargets(slug, shapes),
  });
  const targets = {
    byShape: targetsQuery.data ?? NO_TARGETS,
    loading: targetsQuery.isPending,
    failed: targetsQuery.isError,
  };
  const targetsByShape = targets.byShape;

  const [active, setActive] = useState(sources[0]?.key ?? '');
  const [progress, setProgress] = useState<StageProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [guard, setGuard] = useState<Flagged | null>(null);
  const [guardBusy, setGuardBusy] = useState(false);
  const [guardError, setGuardError] = useState<string | null>(null);

  /** Each source's mapping: the one in progress, or a first one (saved or automatic). */
  const resolved = useMemo(() => {
    const result: Mappings = {};
    for (const source of sources) {
      const targets = targetsByShape[source.shape];
      if (!source.data || !targets) continue;
      const current = mappings[source.key];
      result[source.key] =
        current &&
        current.shape === source.shape &&
        sameHeaders(current.headers, source.data.headers)
          ? current
          : initialMapping(source.data, source.shape, targets, source.saved?.column_mapping);
    }
    return result;
  }, [sources, mappings, targetsByShape]);

  const { loading, failed } = targets;
  const other = { note: t('imports.map.note'), ignore: t('imports.map.ignore') };

  const problems = sources.flatMap((source) => {
    const mapping = resolved[source.key];
    const targets = targetsByShape[source.shape];
    if (!mapping || !targets) return [];
    const name = sourceName(source, t);
    return mappingProblems(mapping.columns, source.shape).map((problem) =>
      problem.code === 'required'
        ? t(REQUIRED_MESSAGES[problem.shape], { source: name })
        : t('imports.map.duplicate', {
            source: name,
            target: targetLabel(
              targets,
              mapping.columns[problem.columns[0] ?? 0] ?? IGNORE,
              t,
              other,
            ),
            columns: problem.columns
              .map((column) => mapping.headers[column] || columnKey(column))
              .join(', '),
          }),
    );
  });

  function change(key: string, mapping: SourceMapping) {
    onMappingsChange({ ...resolved, [key]: mapping });
  }

  function acknowledged(current: ImportBatch): PersonalIdAcknowledgement[] {
    return current.options?.personal_id_columns_acknowledged ?? [];
  }

  function firstFlagged(all: Mappings, current: ImportBatch): Flagged | null {
    const done = new Set(acknowledged(current).map((a) => `${a.source_id}:${a.column_key}`));
    for (const source of sources) {
      const mapping = all[source.key];
      if (!mapping || !source.data || !source.saved) continue;
      for (const column of personalIdColumns(source.data, mapping)) {
        if (!done.has(`${source.saved.id}:${columnKey(column)}`))
          return { key: source.key, column };
      }
    }
    return null;
  }

  async function stage(all: Mappings) {
    setError(null);
    try {
      const list = sources.map((source) => {
        const mapping = all[source.key];
        const targets = targetsByShape[source.shape];
        if (!mapping || !targets || !source.data || !source.saved) throw new Error('not ready');
        return {
          sourceId: source.saved.id,
          shape: source.shape,
          data: source.data,
          mapping,
          targets,
        };
      });
      await stageSources(slug, batch.id, list, setProgress);
      onStaged();
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setProgress(null);
    }
  }

  /** The guard first, one flagged column at a time, then staging. */
  function proceed(all: Mappings, current: ImportBatch) {
    onMappingsChange(all);
    const blocked = sources.some(
      (source) => mappingProblems(all[source.key]?.columns ?? [], source.shape).length > 0,
    );
    const flagged = blocked ? null : firstFlagged(all, current);
    setGuard(flagged);
    setGuardError(null);
    if (!flagged && !blocked) void stage(all);
  }

  function skipColumn() {
    if (!guard) return;
    const mapping = resolved[guard.key];
    if (!mapping) return;
    const columns = mapping.columns.map((target, index) =>
      index === guard.column ? IGNORE : target,
    );
    const manual = mapping.manual.map((value, index) => (index === guard.column ? true : value));
    proceed({ ...resolved, [guard.key]: { ...mapping, columns, manual } }, batch);
  }

  async function importAnyway() {
    const source = sources.find((item) => item.key === guard?.key);
    if (!guard || !source?.saved) return;
    setGuardBusy(true);
    setGuardError(null);
    try {
      const updated = await acknowledgePersonalIdColumns(slug, batch.id, [
        ...acknowledged(batch),
        { source_id: source.saved.id, column_key: columnKey(guard.column) },
      ]);
      onBatchChange(updated);
      proceed(resolved, updated);
    } catch (caught) {
      setGuardError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setGuardBusy(false);
    }
  }

  const activeSource = sources.find((source) => source.key === active) ?? sources[0];
  const guardSource = sources.find((source) => source.key === guard?.key);
  const guardMapping = guard ? resolved[guard.key] : undefined;
  const busy = progress !== null;

  return (
    <section className="import-step" aria-labelledby={`${idPrefix}-heading`}>
      <h2 id={`${idPrefix}-heading`}>{t('imports.wizard.steps.map')}</h2>
      <p>{t('imports.map.intro')}</p>
      {loading && <p role="status">{t('imports.map.loading')}</p>}
      {failed && (
        <p className="import-upload__notice" role="alert">
          {t('imports.map.loadFailed')}
        </p>
      )}
      {sources.length > 1 && (
        <div className="import-map__tabs" role="tablist" aria-label={t('imports.map.tabsLabel')}>
          {sources.map((source) => (
            <button
              key={source.key}
              type="button"
              role="tab"
              id={`${idPrefix}-tab-${source.key}`}
              aria-selected={source.key === activeSource?.key}
              aria-controls={`${idPrefix}-panel`}
              className="import-map__tab"
              onClick={() => setActive(source.key)}
            >
              {sourceName(source, t)}
            </button>
          ))}
        </div>
      )}
      {activeSource?.data && resolved[activeSource.key] && targetsByShape[activeSource.shape] && (
        <div
          id={`${idPrefix}-panel`}
          role={sources.length > 1 ? 'tabpanel' : undefined}
          aria-labelledby={sources.length > 1 ? `${idPrefix}-tab-${activeSource.key}` : undefined}
        >
          <SourceMappingTab
            key={activeSource.key}
            idPrefix={`${idPrefix}-${activeSource.key}`}
            sourceName={sourceName(activeSource, t)}
            data={activeSource.data}
            mapping={resolved[activeSource.key] as SourceMapping}
            targets={targetsByShape[activeSource.shape] as ImportTargets}
            readOnly={readOnly || busy}
            onChange={(mapping) => change(activeSource.key, mapping)}
          />
        </div>
      )}
      {problems.length > 0 && !loading && (
        <div className="import-map__problems" role="alert">
          <p>{t('imports.map.problemsLabel')}</p>
          <ul>
            {problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
      )}
      {progress && (
        <div className="import-map__progress">
          <progress
            max={Math.max(progress.total, 1)}
            value={progress.done}
            aria-label={t('imports.map.stagingLabel')}
          />
          <p role="status">
            {t('imports.map.staging', {
              done: formatCount(progress.done),
              total: formatCount(progress.total),
            })}
          </p>
        </div>
      )}
      {error && (
        <p className="import-upload__notice" role="alert">
          {error}
        </p>
      )}
      <div className="import-upload__actions">
        <button
          type="button"
          className="button button--primary"
          disabled={readOnly || busy || loading || failed || problems.length > 0}
          onClick={() => proceed(resolved, batch)}
        >
          {t('imports.map.next')}
        </button>
        <button type="button" className="button" disabled={busy} onClick={onBack}>
          {t('imports.wizard.back')}
        </button>
        <button type="button" className="button" disabled={busy} onClick={onCancel}>
          {t('imports.upload.cancel')}
        </button>
      </div>
      {guard && guardSource && guardMapping && (
        <PersonalIdGuardDialog
          header={guardMapping.headers[guard.column] || columnKey(guard.column)}
          canImport={isAdmin}
          busy={guardBusy}
          error={guardError}
          onSkip={skipColumn}
          onImport={() => void importAnyway()}
        />
      )}
    </section>
  );
}
