import { useInfiniteQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { fetchImportBatches } from '@/api/imports';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { filesText, personName, resultSummary } from '@/features/import/history/historyLabels';
import { StatusChip } from '@/features/import/history/StatusChip';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDateTime } from '@/lib/format';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import '@/features/import/import.css';

export function importHistoryKey(slug: string) {
  return ['org', slug, 'imports', 'history'] as const;
}

/**
 * `/o/:orgSlug/importera/historik` (#61): every import of the organization, newest
 * first, with who ran it ("Tidigare medlem" once they left), when, the result and the
 * status. Every member who may import reads it.
 */
export function ImportHistoryPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const allowed = usePermission('import');
  const list = useInfiniteQuery({
    queryKey: importHistoryKey(slug),
    queryFn: ({ pageParam }) => fetchImportBatches(slug, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next,
    enabled: allowed,
  });
  const title = t('imports.history.title');
  const importLink = (
    <Link className="button button--primary" to={orgPath(slug, '/importera')}>
      {t('imports.history.importRecords')}
    </Link>
  );

  if (!allowed) {
    return (
      <>
        <PageHeader title={title} />
        <section className="state">
          <p role="alert">{t('imports.wizard.noPermission')}</p>
        </section>
      </>
    );
  }

  const batches = list.data?.pages.flatMap((page) => page.batches) ?? [];
  let content;
  if (list.isPending) {
    content = <RouteSkeleton />;
  } else if (list.isError) {
    content = (
      <p role="alert">
        {list.error instanceof ApiError ? errorMessage(list.error) : t('errors.generic')}
      </p>
    );
  } else if (batches.length === 0) {
    content = (
      <section className="state import-history__empty">
        <p>{t('imports.history.empty')}</p>
        {importLink}
      </section>
    );
  } else {
    content = (
      <>
        <table className="import-history__table">
          <thead>
            <tr>
              <th scope="col">{t('imports.history.columns.name')}</th>
              <th scope="col">{t('imports.history.columns.files')}</th>
              <th scope="col">{t('imports.history.columns.by')}</th>
              <th scope="col">{t('imports.history.columns.date')}</th>
              <th scope="col">{t('imports.history.columns.result')}</th>
              <th scope="col">{t('imports.history.columns.status')}</th>
            </tr>
          </thead>
          <tbody>
            {batches.map((batch) => (
              <tr key={batch.id}>
                <td>
                  <Link to={orgPath(slug, `/importera/historik/${encodeURIComponent(batch.id)}`)}>
                    {batch.name}
                  </Link>
                </td>
                <td>{filesText(batch, t)}</td>
                <td>{personName(batch.created_by, t)}</td>
                <td>
                  <time dateTime={batch.committed_at ?? batch.created_at}>
                    {formatDateTime(batch.committed_at ?? batch.created_at)}
                  </time>
                </td>
                <td>{resultSummary(batch, t)}</td>
                <td>
                  <StatusChip batch={batch} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {list.hasNextPage && (
          <button
            type="button"
            className="button import-history__more"
            onClick={() => void list.fetchNextPage()}
            disabled={list.isFetchingNextPage}
          >
            {t('imports.history.loadMore')}
          </button>
        )}
      </>
    );
  }

  return (
    <>
      <PageHeader title={title} actions={batches.length > 0 ? importLink : undefined} />
      {content}
    </>
  );
}
