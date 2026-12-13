import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { LeadSources, SourceRow } from '@/api/dashboard';
import { formatCount } from '@/lib/format';
import { systemLabel } from '@/lib/systemValues';

import { formatPercent } from './format';

/**
 * Per källa (#98): Kontaktade, Svarat, Möte and Kund per lead source ("Hur hittade du
 * oss?"), with "Okänd" for units without one. Inbound leads always count here, since most
 * demos start inbound; the rows add up to the total.
 */
export function LeadSourceTable({ data }: { data: LeadSources | undefined }) {
  const { t } = useTranslation();
  const headingId = useId();
  if (data && !data.available) return null;

  const cells = (row: SourceRow) => (
    <>
      <td>{formatCount(row.contacted)}</td>
      <td>{formatCount(row.replied)}</td>
      <td>{formatCount(row.meeting)}</td>
      <td>{formatCount(row.won)}</td>
      <td>{formatPercent(row.reply_rate)}</td>
    </>
  );

  return (
    <section className="dashboard-card" aria-labelledby={headingId}>
      <header className="dashboard-card__header">
        <h2 id={headingId} className="dashboard-card__title">
          {t('dashboard.sources.title')}
        </h2>
      </header>
      {data === undefined ? (
        <p>{t('common.loading')}</p>
      ) : (
        <div
          className="dashboard-table__scroll"
          // Scrolls sideways on a phone: focusable so the keyboard can scroll it too.
          role="group"
          aria-labelledby={headingId}
          tabIndex={0}
        >
          <table className="dashboard-table">
            <thead>
              <tr>
                <th scope="col">{t('dashboard.sources.source')}</th>
                <th scope="col">{t('dashboard.funnel.steps.contacted')}</th>
                <th scope="col">{t('dashboard.funnel.steps.replied')}</th>
                <th scope="col">{t('dashboard.funnel.steps.meeting')}</th>
                <th scope="col">{data.last_step_label}</th>
                <th scope="col">{t('dashboard.replies.replyRate')}</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.value ?? ''}>
                  <th scope="row">
                    {row.label !== null
                      ? systemLabel(t, row.system_key, row.label)
                      : (row.value ?? t('dashboard.sources.unknown'))}
                  </th>
                  {cells(row)}
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row">{t('dashboard.sources.total')}</th>
                {cells(data.total)}
              </tr>
            </tfoot>
          </table>
        </div>
      )}
      <p className="dashboard-card__note">
        {t('dashboard.sources.note', { min: data?.min_units ?? 5 })}
      </p>
    </section>
  );
}
