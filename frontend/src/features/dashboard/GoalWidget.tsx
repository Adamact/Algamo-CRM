import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { GoalProgress, GoalSegments } from '@/api/goals';
import { formatDate } from '@/lib/format';

import { formatPercent, formatWholeMoney, notCountedText } from './format';

const SEGMENTS: (keyof GoalSegments)[] = ['money', 'product', 'service', 'discount'];

const SEGMENT_LABELS = {
  money: 'dashboard.goals.segments.money',
  product: 'dashboard.goals.segments.product',
  service: 'dashboard.goals.segments.service',
  discount: 'dashboard.goals.segments.discount',
} as const;

function share(part: number, whole: number): string {
  return `${Math.max(0, Math.min(100, (part / whole) * 100))}%`;
}

/**
 * One goal on Översikt (#99): "412 000 kr av 600 000 kr säkrat (69 %)", a bar with the
 * secured value per contribution type and a lighter "I pipeline" part, what is left and
 * the five latest secured deals. The numbers are the server's; the bar is full above 100 %.
 */
export function GoalWidget({ goal }: { goal: GoalProgress }) {
  const { t } = useTranslation();
  const titleId = useId();
  const money = (minor: number) => formatWholeMoney(minor, goal.currency);
  const percent = formatPercent(goal.percent / 100);
  const reached = goal.percent >= 100 && goal.secured_minor >= goal.target_minor;
  const summary = t('dashboard.goals.secured', {
    secured: money(goal.secured_minor),
    target: money(goal.target_minor),
    percent,
  });
  const shown = goal.include_in_kind ? SEGMENTS : (['money'] as const);
  // Segments fill the bar in order; past the target the bar is simply full.
  const parts = shown.map((key, index) => {
    const before = shown.slice(0, index).reduce((sum, k) => sum + goal.segments[k], 0);
    const value = goal.segments[key];
    return { key, value, width: Math.max(0, Math.min(value, goal.target_minor - before)) };
  });
  const used = shown.reduce((sum, k) => sum + goal.segments[k], 0);
  const pipelineWidth = Math.max(0, Math.min(goal.in_pipeline_minor, goal.target_minor - used));
  const notCounted = notCountedText(goal.other_currency);

  return (
    <section className="dashboard-card goal-widget" aria-labelledby={titleId}>
      <div className="dashboard-card__header">
        <h2 id={titleId} className="dashboard-card__title">
          {goal.name}
          {!goal.include_in_kind && (
            <span className="dashboard-card__badge">{t('dashboard.goals.moneyOnly')}</span>
          )}
        </h2>
        <span className="dashboard-card__note">
          {t('dashboard.goals.period', {
            from: formatDate(goal.period_start),
            to: formatDate(goal.period_end),
          })}
          {' · '}
          {goal.pipeline?.name ?? t('dashboard.goals.allPipelines')}
        </span>
      </div>

      <p className="goal-widget__summary">
        {reached ? t('dashboard.goals.reached', { percent }) : summary}
      </p>
      {reached && <p className="goal-widget__detail">{summary}</p>}

      <div className="goal-widget__bar" role="img" aria-label={summary}>
        {parts.map(
          (part) =>
            part.width > 0 && (
              <span
                key={part.key}
                className={`goal-widget__segment goal-widget__segment--${part.key}`}
                style={{ width: share(part.width, goal.target_minor) }}
              />
            ),
        )}
        {pipelineWidth > 0 && (
          <span
            className="goal-widget__segment goal-widget__segment--pipeline"
            style={{ width: share(pipelineWidth, goal.target_minor) }}
          />
        )}
      </div>

      <ul className="goal-widget__legend">
        {parts.map((part) => (
          <li key={part.key}>
            <span
              className={`goal-widget__swatch goal-widget__segment--${part.key}`}
              aria-hidden="true"
            />
            {t(SEGMENT_LABELS[part.key])} <strong>{money(part.value)}</strong>
          </li>
        ))}
        {goal.status !== 'ended' && (
          <li>
            <span
              className="goal-widget__swatch goal-widget__segment--pipeline"
              aria-hidden="true"
            />
            {t('dashboard.goals.inPipeline')} <strong>{money(goal.in_pipeline_minor)}</strong>
          </li>
        )}
      </ul>

      <p className="goal-widget__detail">
        {!reached && t('dashboard.goals.remaining', { amount: money(goal.remaining_minor) })}
        {!reached && ' · '}
        {goal.status === 'ended'
          ? t('dashboard.goals.ended')
          : goal.status === 'upcoming'
            ? t('dashboard.goals.upcoming', { date: formatDate(goal.period_start) })
            : t('dashboard.goals.daysLeft', { count: goal.days_left ?? 0 })}
      </p>
      {notCounted && <p className="dashboard-card__note">{notCounted}</p>}

      <h3 className="goal-widget__subtitle">{t('dashboard.goals.latest')}</h3>
      {goal.latest.length === 0 ? (
        <p className="dashboard-card__note">{t('dashboard.goals.noneSecured')}</p>
      ) : (
        <ul className="goal-widget__latest">
          {goal.latest.map((deal) => (
            <li key={deal.deal_id}>
              <span>
                {deal.company_name ?? deal.name}
                <span className="dashboard-card__note"> · {formatDate(deal.closed_on)}</span>
              </span>
              <strong>{money(deal.value_minor)}</strong>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Every goal with "Visa på översikten", the current ones first (the server's order). */
export function GoalWidgets({ goals }: { goals: GoalProgress[] | undefined }) {
  if (!goals || goals.length === 0) return null;
  return (
    <div className="dashboard-grid goal-widgets">
      {goals.map((goal) => (
        <GoalWidget key={goal.id} goal={goal} />
      ))}
    </div>
  );
}
