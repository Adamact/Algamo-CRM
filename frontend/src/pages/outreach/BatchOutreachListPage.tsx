import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { deleteBatch, outreachKey, useBatches } from '@/api/outreachBatches';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { orgPath, useOrg } from '@/org/useOrg';

import '@/features/batch-outreach/batch-outreach.css';

/** `/o/:orgSlug/utskick` (#145): earlier batches, "Mina" by default. */
export function BatchOutreachListPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const [mine, setMine] = useState(true);
  const list = useBatches(mine);
  const queryClient = useQueryClient();
  const toast = useToast();

  async function remove(id: string) {
    try {
      await deleteBatch(slug, id);
      await queryClient.invalidateQueries({ queryKey: outreachKey(slug) });
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    }
  }

  return (
    <>
      <PageHeader title={t('batchOutreach.list.title')} />
      <div className="batch-outreach">
        <p className="muted">{t('batchOutreach.list.intro')}</p>
        <div
          role="group"
          aria-label={t('batchOutreach.list.filter')}
          className="batch-outreach__filter"
        >
          <button
            type="button"
            className="button"
            aria-pressed={mine}
            onClick={() => setMine(true)}
          >
            {t('batchOutreach.list.mine')}
          </button>
          <button
            type="button"
            className="button"
            aria-pressed={!mine}
            onClick={() => setMine(false)}
          >
            {t('batchOutreach.list.all')}
          </button>
        </div>
        {list.isPending ? (
          <RouteSkeleton />
        ) : list.isError ? (
          <p role="alert">{t('errors.generic')}</p>
        ) : list.data.length === 0 ? (
          <p>{t('batchOutreach.list.empty')}</p>
        ) : (
          <table className="batch-outreach__table">
            <thead>
              <tr>
                <th scope="col">{t('fields.outreach_batch.name.label')}</th>
                <th scope="col">{t('batchOutreach.list.createdBy')}</th>
                <th scope="col">{t('batchOutreach.list.date')}</th>
                <th scope="col">{t('fields.outreach_batch.status.label')}</th>
                <th scope="col">{t('batchOutreach.list.counts')}</th>
                <th scope="col">
                  <span className="visually-hidden">{t('batchOutreach.list.actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.data.map((batch) => (
                <tr key={batch.id}>
                  <td>
                    <Link to={orgPath(slug, `/utskick/${batch.id}`)}>{batch.name}</Link>
                  </td>
                  <td>{batch.created_by.name ?? t('batchOutreach.unnamed')}</td>
                  <td>{formatDate(batch.created_at)}</td>
                  <td>{t(`fields.outreach_batch.status.${batch.status}`)}</td>
                  <td>
                    {t('batchOutreach.list.countsText', {
                      created: batch.counts.created ?? 0,
                      skipped: batch.counts.skipped ?? 0,
                      failed: batch.counts.failed ?? 0,
                    })}
                  </td>
                  <td>
                    {batch.status === 'preview' && batch.is_mine && (
                      <button
                        type="button"
                        className="button button--link"
                        onClick={() => void remove(batch.id)}
                      >
                        {t('batchOutreach.list.delete')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
