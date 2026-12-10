import { useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  analyzeImportBatch,
  type ImportBatch,
  type ImportBatchDetail,
  type ImportEntity,
  startImportCommit,
} from '@/api/imports';
import type { ReviewFilter } from '@/features/import/review/ReviewToolbar';
import { importBatchKey, useImportBatchQuery } from '@/features/import/wizard/useImportBatch';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatCount } from '@/lib/format';
import { orgPath } from '@/org/useOrg';

import { CommitConfirmDialog } from './CommitConfirmDialog';
import { planLines, plannedUpdates, plannedWrites } from './commitLabels';
import { DoneScreen } from './DoneScreen';

/** The client polls the batch every 2 s while the worker imports (#60). */
export const COMMIT_POLL_MS = 2_000;
/** No finished chunk for this long: "Pausad" (the worker restarted or crashed). */
export const PAUSED_AFTER_MS = 2 * 60 * 1_000;

const DONE = new Set(['committed', 'partially_committed']);
const RUNNING = new Set(['committing', 'undoing']);

function committing(detail: ImportBatchDetail | undefined) {
  return RUNNING.has(detail?.batch.status ?? '');
}

export function isPaused(batch: ImportBatch, now: number = Date.now()): boolean {
  if (batch.status !== 'committing' || !batch.last_activity_at) return false;
  return now - new Date(batch.last_activity_at).getTime() > PAUSED_AFTER_MS;
}

interface CommitStepProps {
  slug: string;
  batch: ImportBatch;
  readOnly: boolean;
  onBack: () => void;
  onCancel: () => void;
  /** A summary line: back to "Granska" on those rows. */
  onReview: (filter: ReviewFilter, entity: ImportEntity | null) => void;
  onImportMore: () => void;
}

/**
 * Step 4 "Importera" (#60): "Det här kommer att hända" (the plan of "Analysera", the dry
 * run of #59, which writes staging only), "Starta import", then the worker's progress
 * ("Importerar… 1 250 av 2 400 rader", "Pausad" → "Fortsätt import") and "Importen är
 * klar". Closing the tab does not stop the import: the batch is polled, not streamed.
 */
export function CommitStep({
  slug,
  batch,
  readOnly,
  onBack,
  onCancel,
  onReview,
  onImportMore,
}: CommitStepProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const detail = useImportBatchQuery(slug, batch.id, true, (data) =>
    committing(data) ? COMMIT_POLL_MS : false,
  );
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const summaryId = useId();

  const current = detail.data?.batch ?? batch;
  const counts = current.counts;
  const plan = counts?.plan;
  const status = current.status;

  async function refresh() {
    await queryClient.invalidateQueries({ queryKey: importBatchKey(slug, batch.id) });
  }

  async function start(confirmUpdates: boolean) {
    setBusy(true);
    setError(null);
    try {
      await startImportCommit(slug, batch.id, confirmUpdates);
      setConfirming(false);
      await refresh();
    } catch (failure) {
      setError(failure instanceof ApiError ? errorMessage(failure) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  async function rerun() {
    setBusy(true);
    setError(null);
    try {
      await analyzeImportBatch(slug, batch.id);
      await refresh();
    } catch (failure) {
      setError(failure instanceof ApiError ? errorMessage(failure) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  let body;
  if (detail.isPending && !detail.data) {
    body = <p role="status">{t('common.loading')}</p>;
  } else if (DONE.has(status)) {
    body = (
      <DoneScreen
        slug={slug}
        batch={current}
        sources={detail.data?.sources ?? []}
        mayUndo={!readOnly}
        onImportMore={onImportMore}
      />
    );
  } else if (status === 'committing') {
    const progress = current.progress?.commit;
    const done = progress?.done ?? 0;
    const total = progress?.total ?? 0;
    const paused = isPaused(current);
    body = (
      <div className="import-commit__progress">
        <p role="status">
          {t('imports.commit.progress.count', {
            done: formatCount(done),
            total: formatCount(total),
          })}
        </p>
        <progress max={Math.max(total, 1)} value={done} aria-hidden="true" />
        {paused ? (
          <>
            <p role="alert">{t('imports.commit.progress.paused')}</p>
            <button
              type="button"
              className="button button--primary"
              disabled={busy || readOnly}
              onClick={() => void start(true)}
            >
              {t('imports.commit.progress.resume')}
            </button>
          </>
        ) : (
          <p>{t('imports.commit.progress.background')}</p>
        )}
        {error && <p role="alert">{error}</p>}
      </div>
    );
  } else if (status === 'undoing' || status === 'undone') {
    // "Ångra import" (#61): the history's detail page tells what it did.
    body = (
      <div className="import-commit__progress">
        <p role="status">
          {status === 'undone'
            ? t('imports.history.status.undone')
            : t('imports.history.status.undoing')}
        </p>
        <div className="import-upload__actions">
          <Link
            className="button"
            to={orgPath(slug, `/importera/historik/${encodeURIComponent(batch.id)}`)}
          >
            {t('imports.history.detail.open')}
          </Link>
          <button type="button" className="button button--primary" onClick={onImportMore}>
            {t('imports.commit.done.more')}
          </button>
        </div>
      </div>
    );
  } else if (status === 'failed') {
    body = (
      <div className="import-commit__progress">
        <p role="alert">{t('imports.commit.failed')}</p>
        <div className="import-upload__actions">
          <button type="button" className="button button--primary" onClick={onImportMore}>
            {t('imports.commit.done.more')}
          </button>
        </div>
      </div>
    );
  } else if (status !== 'planned' || !plan) {
    // Rows changed after "Analysera": the plan is "Inaktuell" until it runs again.
    body = (
      <>
        <p role="status">{t('imports.commit.stale')}</p>
        {error && <p role="alert">{error}</p>}
        <div className="import-upload__actions">
          <button type="button" className="button" onClick={onBack}>
            {t('imports.wizard.back')}
          </button>
          <button
            type="button"
            className="button button--primary"
            disabled={busy || readOnly || status !== 'draft'}
            onClick={() => void rerun()}
          >
            {t('imports.commit.rerun')}
          </button>
        </div>
      </>
    );
  } else {
    const lines = planLines(plan, counts, t);
    const writes = plannedWrites(plan);
    body = (
      <>
        <h3 id={summaryId}>{t('imports.commit.summaryHeading')}</h3>
        {lines.length > 0 ? (
          <ul className="import-commit__lines" aria-labelledby={summaryId}>
            {lines.map((line) => (
              <li key={line.key}>
                <button
                  type="button"
                  className="import-commit__line"
                  onClick={() => onReview(line.filter, line.entity)}
                >
                  {line.text}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p>{t('imports.commit.nothing')}</p>
        )}
        {error && !confirming && <p role="alert">{error}</p>}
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
            disabled={readOnly || writes === 0}
            onClick={() => {
              setError(null);
              setConfirming(true);
            }}
          >
            {t('imports.commit.start')}
          </button>
        </div>
        {confirming && (
          <CommitConfirmDialog
            lines={lines}
            updates={plannedUpdates(plan) > 0}
            busy={busy}
            error={error}
            onConfirm={(confirmUpdates) => void start(confirmUpdates)}
            onKeep={() => setConfirming(false)}
          />
        )}
      </>
    );
  }

  return (
    <section className="import-step import-commit" aria-labelledby="import-commit-heading">
      <h2 id="import-commit-heading">{t('imports.wizard.steps.commit')}</h2>
      {body}
    </section>
  );
}
