import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router';

import {
  ACTIVE,
  type BatchDetail,
  type BatchItem,
  cancelBatch,
  outreachKey,
  retryFailed,
  useBatch,
} from '@/api/outreachBatches';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { orgPath, useOrg } from '@/org/useOrg';

import '@/features/batch-outreach/batch-outreach.css';

/** Outlook on the web; the folder "CRM-utskick" is in the folder list there. */
const OUTLOOK_URL = 'https://outlook.office.com/mail/';

function draftState(item: BatchItem) {
  if (item.draft?.replied) return 'batchOutreach.report.state.replied' as const;
  if (item.draft?.status === 'sent') return 'batchOutreach.report.state.sent' as const;
  return 'batchOutreach.report.state.draft' as const;
}

/**
 * `/o/:orgSlug/utskick/:batchId` (#145): progress while the drafts are made (polled
 * every 2 s, "Avbryt"), then the report: Skapade, Hoppades över, Misslyckades.
 */
export function BatchOutreachReportPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const { batchId } = useParams();
  const query = useBatch(batchId);
  const queryClient = useQueryClient();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const crumbs = [{ label: t('batchOutreach.list.title'), to: orgPath(slug, '/utskick') }];

  if (query.isPending) return <RouteSkeleton />;
  if (query.isError) {
    return (
      <>
        <PageHeader title={t('batchOutreach.list.title')} breadcrumbs={crumbs} />
        <section className="state">
          <p role="alert">{t('batchOutreach.notFound')}</p>
        </section>
      </>
    );
  }
  const batch: BatchDetail = query.data;

  async function run(action: typeof cancelBatch) {
    setBusy(true);
    try {
      const updated = await action(slug, batch.id);
      queryClient.setQueryData([...outreachKey(slug), 'detail', batch.id], updated);
      await queryClient.invalidateQueries({ queryKey: outreachKey(slug) });
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  const person = (item: BatchItem) => (
    <Link to={orgPath(slug, `/people/${item.person.id}`)}>
      {item.person.name ?? t('batchOutreach.unnamed')}
    </Link>
  );
  const created = batch.items.filter((item) => item.status === 'created');
  const skipped = batch.items.filter((item) => item.status === 'skipped');
  const failed = batch.items.filter((item) => item.status === 'failed');
  const total = batch.items.filter((item) => item.skip_reason === null).length;
  const running = ACTIVE.includes(batch.status);

  return (
    <>
      <PageHeader
        title={batch.name}
        breadcrumbs={[...crumbs, { label: batch.name }]}
        actions={
          batch.is_mine && created.length > 0 ? (
            <a className="button" href={OUTLOOK_URL} target="_blank" rel="noreferrer">
              {t('batchOutreach.report.openFolder')}
            </a>
          ) : undefined
        }
      />
      <div className="batch-outreach">
        <p>
          {t(`fields.outreach_batch.status.${batch.status}`)}
          {' · '}
          {t('batchOutreach.report.by', {
            name: batch.created_by.name ?? t('batchOutreach.unnamed'),
            date: formatDate(batch.created_at),
          })}
        </p>
        {batch.status === 'preview' && batch.is_mine && (
          <p>
            <Link
              className="button button--primary"
              to={orgPath(slug, `/utskick/ny?batch=${batch.id}`)}
            >
              {t('batchOutreach.report.continue')}
            </Link>
          </p>
        )}
        {running && (
          <div className="batch-outreach__progress">
            <label>
              {t('batchOutreach.report.progress', { done: created.length, total })}
              <progress max={total || 1} value={created.length} />
            </label>
            {batch.is_mine && (
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void run(cancelBatch)}
              >
                {t('batchOutreach.report.cancel')}
              </button>
            )}
          </div>
        )}
        <section className="batch-outreach__group">
          <h2>{t('batchOutreach.report.created', { count: created.length })}</h2>
          <ul>
            {created.map((item) => (
              <li key={item.id}>
                {person(item)} <span className="muted">{item.to}</span>{' '}
                <span className="chip">{t(draftState(item))}</span>
                {item.follow_up_due && (
                  <span className="muted">
                    {' '}
                    {t('batchOutreach.report.followUp', { date: formatDate(item.follow_up_due) })}
                  </span>
                )}
                {item.draft?.url && (
                  <>
                    {' '}
                    <a href={item.draft.url} target="_blank" rel="noreferrer">
                      {t('batchOutreach.report.open')}
                    </a>
                  </>
                )}
              </li>
            ))}
          </ul>
        </section>
        {skipped.length > 0 && (
          <section className="batch-outreach__group">
            <h2>{t('batchOutreach.report.skipped', { count: skipped.length })}</h2>
            <ul>
              {skipped.map((item) => (
                <li key={item.id}>
                  {person(item)}{' '}
                  <span className="muted">
                    {item.skip_reason &&
                      t(`fields.outreach_batch_item.skip_reason.${item.skip_reason}`)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
        {failed.length > 0 && (
          <section className="batch-outreach__group">
            <h2>{t('batchOutreach.report.failed', { count: failed.length })}</h2>
            <ul>
              {failed.map((item) => (
                <li key={item.id}>
                  {person(item)}{' '}
                  <span className="muted">
                    {t(
                      item.error === 'needs_reauth'
                        ? 'batchOutreach.report.reauth'
                        : item.error === 'throttled'
                          ? 'batchOutreach.report.throttled'
                          : 'batchOutreach.report.failedOther',
                    )}
                  </span>
                </li>
              ))}
            </ul>
            {batch.is_mine && batch.status === 'completed_with_errors' && (
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void run(retryFailed)}
              >
                {t('batchOutreach.report.retry')}
              </button>
            )}
          </section>
        )}
      </div>
    </>
  );
}
