import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { AttemptKey, ReplyRate } from '@/api/dashboard';
import { formatCount } from '@/lib/format';

import { formatPercent } from './format';
import { intlLocale } from '@/i18n/locale';

const decimal = () => new Intl.NumberFormat(intlLocale(), { maximumFractionDigits: 1 });

const ATTEMPT_LABELS = {
  first: 'dashboard.replies.attempts.first',
  follow_up_1: 'dashboard.replies.attempts.follow_up_1',
  follow_up_2: 'dashboard.replies.attempts.follow_up_2',
  follow_up_3_plus: 'dashboard.replies.attempts.follow_up_3_plus',
} as const satisfies Record<AttemptKey, string>;

/**
 * Svar (#98): Svarsfrekvens (Svarat / Kontaktade), Mediantid till svar in working days, and
 * Svar per försök: how many reached at each attempt answered after it. Rates are hidden
 * below 5 contacted ("För lite data").
 */
export function ReplyRateWidgets({ data }: { data: ReplyRate | undefined }) {
  const { t } = useTranslation();
  const headingId = useId();
  const [asTable, setAsTable] = useState(false);
  const largest = Math.max(1, ...(data?.attempts ?? []).map((attempt) => attempt.reached));

  function attempts() {
    if (!data) return null;
    if (asTable) {
      return (
        <table className="dashboard-table">
          <thead>
            <tr>
              <th scope="col">{t('dashboard.replies.attempt')}</th>
              <th scope="col">{t('dashboard.replies.reached')}</th>
              <th scope="col">{t('dashboard.replies.replied')}</th>
              <th scope="col">{t('dashboard.replies.rate')}</th>
            </tr>
          </thead>
          <tbody>
            {data.attempts.map((attempt) => (
              <tr key={attempt.key}>
                <th scope="row">{t(ATTEMPT_LABELS[attempt.key])}</th>
                <td>{formatCount(attempt.reached)}</td>
                <td>{formatCount(attempt.replied)}</td>
                <td>{formatPercent(attempt.rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    return (
      <ul className="dashboard-bars">
        {data.attempts.map((attempt) => (
          <li key={attempt.key} className="dashboard-bars__row">
            <span className="dashboard-bars__label">
              <span className="truncate">{t(ATTEMPT_LABELS[attempt.key])}</span>
              <span className="dashboard-bars__value">
                {t('dashboard.replies.ofReached', {
                  replied: formatCount(attempt.replied),
                  reached: formatCount(attempt.reached),
                })}
                {attempt.rate !== null && ` · ${formatPercent(attempt.rate)}`}
              </span>
            </span>
            <span className="dashboard-bars__track" aria-hidden="true">
              {attempt.replied > 0 && (
                <span
                  className="dashboard-bars__fill"
                  style={{ width: `${(attempt.replied / largest) * 100}%` }}
                />
              )}
            </span>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <section className="dashboard-card" aria-labelledby={headingId}>
      <header className="dashboard-card__header">
        <h2 id={headingId} className="dashboard-card__title">
          {t('dashboard.replies.title')}
        </h2>
        <div className="dashboard-card__controls">
          <label className="dashboard-toggle">
            <input
              type="checkbox"
              checked={asTable}
              onChange={(event) => setAsTable(event.target.checked)}
            />
            {t('dashboard.pipeline.asTable')}
          </label>
        </div>
      </header>
      <p className="dashboard-card__note">{t('dashboard.replies.definition')}</p>
      {data === undefined && <p>{t('common.loading')}</p>}
      {data && data.contacted === 0 && (
        <p className="dashboard-empty">{t('dashboard.funnel.empty')}</p>
      )}
      {data && data.contacted > 0 && (
        <>
          <dl className="dashboard-figures">
            <div>
              <dt>{t('dashboard.replies.replyRate')}</dt>
              <dd>{formatPercent(data.reply_rate)}</dd>
            </div>
            <div>
              <dt>{t('dashboard.replies.median')}</dt>
              <dd>
                {data.median_working_days === null
                  ? '–'
                  : t('dashboard.replies.workingDays', {
                      count: data.median_working_days,
                      days: decimal().format(data.median_working_days),
                    })}
              </dd>
            </div>
          </dl>
          {!data.enough_data && (
            <p className="dashboard-card__note" role="status">
              {t('dashboard.funnel.tooLittleData', { min: data.min_units })}
            </p>
          )}
          <h3 className="dashboard-subtitle">{t('dashboard.replies.perAttempt')}</h3>
          {attempts()}
        </>
      )}
    </section>
  );
}
