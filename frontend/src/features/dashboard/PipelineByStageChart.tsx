import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  type TooltipContentProps,
  XAxis,
  YAxis,
} from 'recharts';

import type { PipelineByStage, StageBar } from '@/api/dashboard';
import { formatCount } from '@/lib/format';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { Can } from '@/org/Can';

import { formatCompactMoney, formatWholeMoney, notCountedText, sumCounts } from './format';
import { type Measure, type MeasureParam, MEASURES } from './urlState';

const MEASURE_LABELS = {
  count: 'dashboard.pipeline.count',
  value: 'dashboard.pipeline.value',
  weighted: 'dashboard.pipeline.weighted',
} as const satisfies Record<Measure, string>;

function measured(stage: StageBar, measure: Measure): number {
  if (measure === 'count') return stage.count;
  return measure === 'value' ? stage.value_minor : stage.weighted_minor;
}

interface PipelineByStageChartProps {
  data: PipelineByStage | undefined;
  measure: Measure;
  showClosed: boolean;
  asTable: boolean;
  /** Affärer filtered to the stage (and the dashboard's Ansvarig). */
  stageHref: (stage: StageBar) => string;
  onMeasure: (measure: MeasureParam) => void;
  onShowClosed: (on: boolean) => void;
  onAsTable: (on: boolean) => void;
  onCreateDeal: () => void;
}

/**
 * Pipeline per steg (#97), "Nuläge": the pipeline's stages in their configured order as
 * bars of Antal, Värde or Viktat värde. Won and lost stages only with "Visa vunna/
 * förlorade". A bar opens Affärer filtered to its stage. "Visa som tabell" shows the same
 * numbers as a table; at phone width the bars become a list.
 */
export function PipelineByStageChart({
  data,
  measure,
  showClosed,
  asTable,
  stageHref,
  onMeasure,
  onShowClosed,
  onAsTable,
  onCreateDeal,
}: PipelineByStageChartProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const phone = useMediaQuery(MOBILE_QUERY);
  const headingId = useId();
  const currency = data?.pipeline?.currency ?? 'SEK';
  const stages = (data?.stages ?? []).filter((stage) => showClosed || stage.category === 'open');
  const empty = data !== undefined && (data.stages ?? []).every((stage) => stage.count === 0);
  const notCounted = notCountedText(sumCounts(stages.map((stage) => stage.other_currency)));

  const format = (value: number) =>
    measure === 'count' ? formatCount(value) : formatWholeMoney(value, currency);
  const tick = (value: number) =>
    measure === 'count' ? formatCount(value) : formatCompactMoney(value, currency);
  const describe = (stage: StageBar) =>
    t('dashboard.pipeline.tooltip', {
      stage: stage.name,
      count: stage.count,
      value: formatWholeMoney(
        measure === 'weighted' ? stage.weighted_minor : stage.value_minor,
        currency,
      ),
    });
  const largest = Math.max(1, ...stages.map((stage) => measured(stage, measure)));

  function body() {
    if (data === undefined) return <p>{t('common.loading')}</p>;
    if (empty) {
      return (
        <div className="dashboard-empty">
          <p>{t('dashboard.pipeline.empty')}</p>
          <Can permission="records.write">
            <button type="button" className="button button--primary" onClick={onCreateDeal}>
              {t('dashboard.pipeline.createDeal')}
            </button>
          </Can>
        </div>
      );
    }
    if (asTable) {
      return (
        <table className="dashboard-table">
          <thead>
            <tr>
              <th scope="col">{t('dashboard.pipeline.stage')}</th>
              <th scope="col">{t('dashboard.pipeline.count')}</th>
              <th scope="col">{t('dashboard.pipeline.value')}</th>
              <th scope="col">{t('dashboard.pipeline.weighted')}</th>
            </tr>
          </thead>
          <tbody>
            {stages.map((stage) => (
              <tr key={stage.id}>
                <th scope="row">
                  <Link to={stageHref(stage)}>{stage.name}</Link>
                </th>
                <td>{formatCount(stage.count)}</td>
                <td>{formatWholeMoney(stage.value_minor, currency)}</td>
                <td>{formatWholeMoney(stage.weighted_minor, currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    if (phone) {
      return (
        <ul className="dashboard-bars">
          {stages.map((stage) => (
            <li key={stage.id}>
              <Link to={stageHref(stage)} className="dashboard-bars__row">
                <span className="dashboard-bars__label">
                  <span className="truncate">{stage.name}</span>
                  <span className="dashboard-bars__value">{format(measured(stage, measure))}</span>
                </span>
                <span className="dashboard-bars__track" aria-hidden="true">
                  <span
                    className="dashboard-bars__fill"
                    style={{ width: `${(measured(stage, measure) / largest) * 100}%` }}
                  />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      );
    }
    return (
      <figure
        className="dashboard-chart"
        role="img"
        aria-label={t('dashboard.pipeline.chartLabel', {
          measure: t(MEASURE_LABELS[measure]),
          pipeline: data.pipeline?.name ?? '',
        })}
      >
        <ResponsiveContainer width="100%" height={280}>
          <BarChart data={stages} margin={{ top: 8, right: 8, bottom: 8, left: 8 }}>
            <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
            <XAxis
              dataKey="name"
              interval={0}
              tickLine={false}
              axisLine={{ stroke: 'var(--chart-grid)' }}
              tick={{ fill: 'var(--chart-axis)', fontSize: 12 }}
            />
            <YAxis
              tickFormatter={tick}
              allowDecimals={false}
              tickLine={false}
              axisLine={false}
              width={72}
              tick={{ fill: 'var(--chart-axis)', fontSize: 12 }}
            />
            <Tooltip
              cursor={{ fill: 'var(--chart-cursor)' }}
              content={({ active, payload }: TooltipContentProps) => {
                const stage = payload?.[0]?.payload as StageBar | undefined;
                if (!active || !stage) return null;
                return <div className="dashboard-tooltip">{describe(stage)}</div>;
              }}
            />
            <Bar
              dataKey={(stage: StageBar) => measured(stage, measure)}
              fill="var(--chart-series-1)"
              activeBar={{ fill: 'var(--chart-series-1-hover)' }}
              radius={[4, 4, 0, 0]}
              maxBarSize={56}
              cursor="pointer"
              isAnimationActive={false}
              onClick={(_bar, index) => {
                const stage = stages[index];
                if (stage) void navigate(stageHref(stage));
              }}
            />
          </BarChart>
        </ResponsiveContainer>
      </figure>
    );
  }

  return (
    <section className="dashboard-card" aria-labelledby={headingId}>
      <header className="dashboard-card__header">
        <h2 id={headingId} className="dashboard-card__title">
          {t('dashboard.pipeline.title')}{' '}
          <span className="dashboard-card__badge">{t('dashboard.pipeline.current')}</span>
        </h2>
        <div className="dashboard-card__controls">
          <div
            className="dashboard-segmented"
            role="group"
            aria-label={t('dashboard.pipeline.measure')}
          >
            {(Object.keys(MEASURES) as MeasureParam[]).map((param) => (
              <button
                key={param}
                type="button"
                className="button"
                aria-pressed={MEASURES[param] === measure}
                onClick={() => onMeasure(param)}
              >
                {t(MEASURE_LABELS[MEASURES[param]])}
              </button>
            ))}
          </div>
          <label className="dashboard-toggle">
            <input
              type="checkbox"
              checked={showClosed}
              onChange={(event) => onShowClosed(event.target.checked)}
            />
            {t('dashboard.pipeline.showClosed')}
          </label>
          <label className="dashboard-toggle">
            <input
              type="checkbox"
              checked={asTable}
              onChange={(event) => onAsTable(event.target.checked)}
            />
            {t('dashboard.pipeline.asTable')}
          </label>
        </div>
      </header>
      {body()}
      {!empty && notCounted && <p className="dashboard-card__note">{notCounted}</p>}
      {!empty && showClosed && data && (
        <p className="dashboard-card__note">
          {t('dashboard.pipeline.closedNote', { days: data.closed_days })}
        </p>
      )}
    </section>
  );
}
