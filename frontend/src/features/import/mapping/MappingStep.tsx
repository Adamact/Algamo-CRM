import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { createCustomField } from '@/api/customFields';
import {
  importMappingsKey,
  saveMappingTemplate,
  suggestMappingTemplate,
} from '@/api/importMappings';
import {
  acknowledgePersonalIdColumns,
  type ImportBatch,
  type ImportTargets,
  type PersonalIdAcknowledgement,
} from '@/api/imports';
import type { SourceDraft } from '@/features/import/wizard/sources';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatCount } from '@/lib/format';
import { usePermission } from '@/org/usePermission';

import { type AppliedTemplate, applyTemplate, templateFromMapping } from './applyTemplate';
import { type ColumnTarget, IGNORE, mappingProblems, SHAPE_ENTITIES } from './autoMap';
import { CreateFieldDialog, type NewField } from './CreateFieldDialog';
import { addOption, OBJECT_TYPES } from './createOption';
import { normalizeHeader } from './fold';
import { inferType, selectOptions } from './inferType';
import { REQUIRED_MESSAGES, targetLabel } from './labels';
import { PersonalIdGuardDialog } from './PersonalIdGuardDialog';
import { SaveMappingDialog } from './SaveMappingDialog';
import { SuggestedMappingBanner } from './SuggestedMappingBanner';
import { SourceMappingTab } from './SourceMappingTab';
import {
  columnKey,
  initialMapping,
  personalIdColumns,
  sameHeaders,
  type SourceMapping,
  targetField,
  withDefaults,
} from './sourceMapping';
import { type StageProgress, stageSources } from './stageRows';
import { fetchTargets, importTargetsKey, type TargetsByShape } from './targetsQuery';

export type Mappings = Record<string, SourceMapping>;

interface Flagged {
  key: string;
  column: number;
}

/** Caches that show custom fields and options elsewhere in the app. */
const FIELD_CACHES = ['custom-fields', 'field-options', 'meta'];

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

const NO_TARGETS: TargetsByShape = {};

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
  const [creating, setCreating] = useState<Flagged | null>(null);
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  // Saved mappings (#66): per source, "Använd" or "Nej tack" on the suggestion, and what
  // applying it left out.
  const [decided, setDecided] = useState<Record<string, 'used' | 'dismissed'>>({});
  const [applied, setApplied] = useState<Record<string, AppliedTemplate & { name: string }>>({});
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedName, setSavedName] = useState<string | null>(null);
  const queryClient = useQueryClient();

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

  /** The targets again after creating a field or an option, and the app's own caches. */
  async function freshTargets(shape: SourceDraft['shape']): Promise<ImportTargets | undefined> {
    for (const key of FIELD_CACHES) {
      void queryClient.invalidateQueries({ queryKey: ['org', slug, key] });
    }
    const fresh = await targetsQuery.refetch();
    return fresh.data?.[shape];
  }

  /** Set one column of a source to a target, with fresh value and owner choices. */
  function retarget(key: string, column: number, target: ColumnTarget, targets: ImportTargets) {
    const source = sources.find((item) => item.key === key);
    const mapping = resolved[key];
    if (!source?.data || !mapping) return;
    const columns = mapping.columns.map((current, index) => (index === column ? target : current));
    const manual = mapping.manual.map((current, index) => (index === column ? true : current));
    const values = { ...mapping.values };
    delete values[column];
    change(key, withDefaults({ ...mapping, columns, manual, values }, source.data, targets));
  }

  async function createField(field: NewField) {
    const source = sources.find((item) => item.key === creating?.key);
    if (!creating || !source) return;
    setCreateBusy(true);
    setCreateError(null);
    try {
      const { field: created } = await createCustomField(slug, {
        object_type: OBJECT_TYPES[field.entity],
        label: field.label,
        type: field.type,
        ...(field.type === 'select' ? { options: field.options } : {}),
      });
      const targets = await freshTargets(source.shape);
      if (targets) {
        const target: ColumnTarget = {
          kind: 'field',
          entity: field.entity,
          field: `cf_${created.key}`,
        };
        retarget(creating.key, creating.column, target, targets);
      }
      setCreating(null);
    } catch (caught) {
      setCreateError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setCreateBusy(false);
    }
  }

  async function createOption(key: string, column: number, value: string) {
    const source = sources.find((item) => item.key === key);
    const mapping = resolved[key];
    const target = mapping?.columns[column];
    if (!source || !mapping || !target) return;
    setError(null);
    try {
      await addOption(slug, target, value);
      const targets = await freshTargets(source.shape);
      const option = targets
        ? targetField(targets, target)?.options?.find(
            (item) => normalizeHeader(item.label) === normalizeHeader(value),
          )
        : undefined;
      const latest = resolved[key] ?? mapping;
      if (option) {
        change(key, {
          ...latest,
          values: {
            ...latest.values,
            [column]: {
              ...latest.values[column],
              [value]: { kind: 'option', value: option.value },
            },
          },
        });
      }
    } catch (caught) {
      setError(
        caught instanceof ApiError ? errorMessage(caught) : t('imports.map.createOptionFailed'),
      );
    }
  }

  const activeSource = sources.find((source) => source.key === active) ?? sources[0];
  const activeMapping = activeSource ? resolved[activeSource.key] : undefined;
  const activeTargets = activeSource ? targetsByShape[activeSource.shape] : undefined;
  // Suggested while the user has not mapped anything by hand and not answered yet.
  const suggestFor =
    activeSource?.data &&
    activeMapping &&
    !readOnly &&
    !decided[activeSource.key] &&
    !activeMapping.manual.some(Boolean)
      ? activeSource
      : null;
  const suggestion = useQuery({
    queryKey: [
      ...importMappingsKey(slug),
      'suggest',
      suggestFor?.shape ?? '',
      suggestFor?.data?.headers ?? [],
    ],
    queryFn: () =>
      suggestMappingTemplate(
        slug,
        suggestFor?.shape ?? 'companies',
        suggestFor?.data?.headers ?? [],
      ),
    enabled: suggestFor !== null,
    retry: false,
  });

  function applySuggestion() {
    const template = suggestion.data;
    if (!activeSource?.data || !activeTargets || !template) return;
    const result = applyTemplate(
      template.mapping,
      activeSource.data,
      activeSource.shape,
      activeTargets,
    );
    change(activeSource.key, result.mapping);
    setDecided({ ...decided, [activeSource.key]: 'used' });
    setApplied({ ...applied, [activeSource.key]: { ...result, name: template.name } });
  }

  async function saveTemplate(name: string) {
    if (!activeSource || !activeMapping) return;
    setSaveBusy(true);
    setSaveError(null);
    try {
      const saved = await saveMappingTemplate(slug, {
        name,
        shape: activeSource.shape,
        headers: activeMapping.headers,
        mapping: templateFromMapping(activeMapping),
      });
      void queryClient.invalidateQueries({ queryKey: importMappingsKey(slug) });
      setSavingTemplate(false);
      setSavedName(saved.name);
      setDecided({ ...decided, [activeSource.key]: 'used' });
    } catch (caught) {
      setSaveError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setSaveBusy(false);
    }
  }

  const appliedHere = activeSource ? applied[activeSource.key] : undefined;
  const guardSource = sources.find((source) => source.key === guard?.key);
  const creatingSource = sources.find((source) => source.key === creating?.key);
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
          {suggestFor && suggestion.data && (
            <SuggestedMappingBanner
              name={suggestion.data.name}
              disabled={busy}
              onUse={applySuggestion}
              onDismiss={() => setDecided({ ...decided, [activeSource.key]: 'dismissed' })}
            />
          )}
          {appliedHere && (
            <div className="import-map__applied" role="status">
              <p>{t('imports.map.templates.applied', { name: appliedHere.name })}</p>
              {appliedHere.missing.length > 0 && (
                <p>
                  {t('imports.map.templates.missing', {
                    count: appliedHere.missing.length,
                    formatted: formatCount(appliedHere.missing.length),
                  })}{' '}
                  ({appliedHere.missing.join(', ')})
                </p>
              )}
              {appliedHere.gone.length > 0 && (
                <>
                  <p>{t('imports.map.templates.goneHeading')}</p>
                  <ul>
                    {appliedHere.gone.map((item) => (
                      <li
                        key={`${item.kind}-${'header' in item ? item.header : ''}-${'value' in item ? item.value : ''}`}
                      >
                        {item.kind === 'field'
                          ? t('imports.map.templates.goneField', { header: item.header })
                          : item.kind === 'option'
                            ? t('imports.map.templates.goneOption', {
                                header: item.header,
                                value: item.value,
                              })
                            : t('imports.map.templates.goneOwner', { value: item.value })}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}
          {savedName && (
            <p className="import-map__applied" role="status">
              {t('imports.map.templates.saved', { name: savedName })}
            </p>
          )}
          <SourceMappingTab
            key={activeSource.key}
            idPrefix={`${idPrefix}-${activeSource.key}`}
            sourceName={sourceName(activeSource, t)}
            data={activeSource.data}
            mapping={resolved[activeSource.key] as SourceMapping}
            targets={targetsByShape[activeSource.shape] as ImportTargets}
            readOnly={readOnly || busy}
            onChange={(mapping) => change(activeSource.key, mapping)}
            onCreateField={
              isAdmin && !readOnly
                ? (column) => {
                    setCreateError(null);
                    setCreating({ key: activeSource.key, column });
                  }
                : undefined
            }
            onCreateOption={
              isAdmin && !readOnly
                ? (column, value) => void createOption(activeSource.key, column, value)
                : undefined
            }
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
        {!readOnly && activeMapping && (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => {
              setSaveError(null);
              setSavedName(null);
              setSavingTemplate(true);
            }}
          >
            {t('imports.map.templates.save')}
          </button>
        )}
        <button type="button" className="button" disabled={busy} onClick={onCancel}>
          {t('imports.upload.cancel')}
        </button>
      </div>
      {savingTemplate && (
        <SaveMappingDialog
          busy={saveBusy}
          error={saveError}
          onSave={(name) => void saveTemplate(name)}
          onCancel={() => setSavingTemplate(false)}
        />
      )}
      {creating && creatingSource?.data && (
        <CreateFieldDialog
          header={resolved[creating.key]?.headers[creating.column] || columnKey(creating.column)}
          entities={SHAPE_ENTITIES[creatingSource.shape]}
          suggestedType={inferType(creatingSource.data, creating.column)}
          suggestedOptions={selectOptions(creatingSource.data, creating.column)}
          busy={createBusy}
          error={createError}
          onCreate={(field) => void createField(field)}
          onCancel={() => setCreating(null)}
        />
      )}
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
