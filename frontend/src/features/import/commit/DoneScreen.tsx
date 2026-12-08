import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';

import {
  fetchStagedRows,
  type ImportBatch,
  type ImportEntity,
  type ImportSource,
} from '@/api/imports';
import { formatCount } from '@/lib/format';
import { orgPath } from '@/org/useOrg';

import { UndoButton } from '@/features/import/history/UndoButton';

import { failureText, importedEntities, resultLines } from './commitLabels';

/** The record lists, opened on the import's records (`?import=<batch id>`). */
const LIST_LINKS = {
  company: { path: '/companies', label: 'imports.commit.done.showCompanies' },
  contact: { path: '/people', label: 'imports.commit.done.showPeople' },
  deal: { path: '/deals', label: 'imports.commit.done.showDeals' },
} as const satisfies Record<ImportEntity, { path: string; label: string }>;

const ENTITY_LABELS = {
  company: 'imports.review.entities.company',
  contact: 'imports.review.entities.contact',
  deal: 'imports.review.entities.deal',
} as const satisfies Record<ImportEntity, string>;

/** Shown at most; the rest stay in the batch for "Fortsätt import" and the history (#61). */
const FAILED_LIMIT = 200;

interface DoneScreenProps {
  slug: string;
  batch: ImportBatch;
  sources: ImportSource[];
  /** The importer or an org admin: "Ångra import" (#61). */
  mayUndo: boolean;
  onImportMore: () => void;
}

/** "Importen är klar": what happened, links to the imported records, the failed rows. */
export function DoneScreen({ slug, batch, sources, mayUndo, onImportMore }: DoneScreenProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const result = batch.counts?.result;
  const failed = result?.failed ?? 0;
  const [showFailed, setShowFailed] = useState(false);
  const headingId = useId();
  const failedRows = useQuery({
    queryKey: ['org', slug, 'imports', batch.id, 'failed-rows'],
    queryFn: () => fetchStagedRows(slug, batch.id, { status: 'failed' }, null, FAILED_LIMIT),
    enabled: showFailed,
  });
  const fileOf = new Map(
    sources.map((source) => [
      source.id,
      source.sheet_name
        ? t('imports.map.tabLabel', { file: source.file_name, sheet: source.sheet_name })
        : source.file_name,
    ]),
  );
  const entities = result ? importedEntities(result) : [];

  return (
    <div className="import-commit__done">
      <h3 id={headingId}>
        {failed > 0 ? t('imports.commit.done.partialHeading') : t('imports.commit.done.heading')}
      </h3>
      {result && (
        <ul className="import-commit__lines" aria-labelledby={headingId}>
          {resultLines(result, t).map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
      {entities.length > 0 && (
        <p className="import-commit__links">
          {entities.map((entity) => (
            <Link
              key={entity}
              className="button"
              to={`${orgPath(slug, LIST_LINKS[entity].path)}?import=${encodeURIComponent(batch.id)}`}
            >
              {t(LIST_LINKS[entity].label)}
            </Link>
          ))}
        </p>
      )}
      {failed > 0 && (
        <section className="import-commit__failed">
          <p role="status">
            {t('imports.commit.done.failed', { count: failed, formatted: formatCount(failed) })}
          </p>
          <button
            type="button"
            className="button"
            aria-expanded={showFailed}
            onClick={() => setShowFailed((now) => !now)}
          >
            {t('imports.commit.done.showFailed')}
          </button>
          {showFailed &&
            (failedRows.isPending ? (
              <p role="status">{t('common.loading')}</p>
            ) : failedRows.isError ? (
              <p role="alert">{t('errors.generic')}</p>
            ) : (
              <table className="import-commit__failed-table">
                <thead>
                  <tr>
                    <th scope="col">{t('imports.commit.done.columns.place')}</th>
                    <th scope="col">{t('imports.commit.done.columns.entity')}</th>
                    <th scope="col">{t('imports.commit.done.columns.reason')}</th>
                  </tr>
                </thead>
                <tbody>
                  {failedRows.data.rows.map((row) => (
                    <tr key={row.id}>
                      <td>
                        {t('imports.commit.done.place', {
                          file: fileOf.get(row.source_id) ?? '',
                          row: row.source_row_number,
                        })}
                      </td>
                      <td>{t(ENTITY_LABELS[row.entity_type])}</td>
                      <td>{failureText(row.error_code, t)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ))}
        </section>
      )}
      <div className="import-upload__actions">
        <button type="button" className="button button--primary" onClick={onImportMore}>
          {t('imports.commit.done.more')}
        </button>
        <UndoButton
          slug={slug}
          batch={batch}
          allowed={mayUndo}
          onStarted={() =>
            void navigate(orgPath(slug, `/importera/historik/${encodeURIComponent(batch.id)}`))
          }
        />
      </div>
    </div>
  );
}
