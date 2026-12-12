import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  type DashboardFilters,
  fetchFunnelUnits,
  FUNNEL_UNITS,
  type Funnel,
  type FunnelOptions,
  type FunnelStep,
  type FunnelStepKey,
  funnelKey,
  type FunnelUnit,
} from '@/api/dashboard';
import { Sheet } from '@/components/shell/Sheet';
import i18n from '@/i18n';
import { formatCount } from '@/lib/format';
import { orgPath } from '@/org/useOrg';

import { formatPercent } from './format';

export const STEP_LABELS = {
  contacted: 'dashboard.funnel.steps.contacted',
  replied: 'dashboard.funnel.steps.replied',
  meeting: 'dashboard.funnel.steps.meeting',
  offer: 'dashboard.funnel.steps.offer',
} as const satisfies Record<Exclude<FunnelStepKey, 'won'>, string>;

const UNIT_LABELS = {
  company: 'dashboard.funnel.units.company',
  contact: 'dashboard.funnel.units.contact',
} as const satisfies Record<FunnelUnit, string>;

/** The step's name: the last one is the organization's own ("Kund", "Sponsor"). */
export function stepLabel(key: FunnelStepKey, lastStepLabel: string): string {
  return key === 'won' ? lastStepLabel : i18n.t(STEP_LABELS[key]);
}

interface FunnelChartProps {
  data: Funnel | undefined;
  slug: string;
  filters: DashboardFilters;
  options: FunnelOptions;
  onUnit: (unit: FunnelUnit) => void;
  onInbound: (on: boolean) => void;
}

/**
 * Tratt (#98): Kontaktade → Svarat → Möte → Offert → Kund for the period, as horizontal
 * bars with the count, the share of the step before and of the top. A step opens a list of
 * its companies (or contacts). "Räkna per" and "Inkludera inkommande leads" are in the URL;
 * below 5 contacted the rates are hidden.
 */
export function FunnelChart({ data, slug, filters, options, onUnit, onInbound }: FunnelChartProps) {
  const { t } = useTranslation();
  const headingId = useId();
  const [asTable, setAsTable] = useState(false);
  const [open, setOpen] = useState<FunnelStep | null>(null);
  const last = data?.last_step_label ?? '';
  const top = data?.steps[0]?.count ?? 0;

  function body() {
    if (data === undefined) return <p>{t('common.loading')}</p>;
    if (top === 0) return <p className="dashboard-empty">{t('dashboard.funnel.empty')}</p>;
    if (asTable) {
      return (
        <table className="dashboard-table">
          <thead>
            <tr>
              <th scope="col">{t('dashboard.funnel.step')}</th>
              <th scope="col">{t('dashboard.funnel.count')}</th>
              <th scope="col">{t('dashboard.funnel.ofPrevious')}</th>
              <th scope="col">{t('dashboard.funnel.ofTop')}</th>
            </tr>
          </thead>
          <tbody>
            {data.steps.map((step) => (
              <tr key={step.key}>
                <th scope="row">
                  <button
                    type="button"
                    className="dashboard-link-button"
                    onClick={() => setOpen(step)}
                  >
                    {stepLabel(step.key, last)}
                  </button>
                </th>
                <td>{formatCount(step.count)}</td>
                <td>{step.key === 'contacted' ? '' : formatPercent(step.of_previous)}</td>
                <td>{formatPercent(step.of_top)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    return (
      <ol className="dashboard-funnel">
        {data.steps.map((step) => (
          <li key={step.key}>
            <button type="button" className="dashboard-funnel__row" onClick={() => setOpen(step)}>
              {/* The visible text is the name, rates included (#291); the hidden
                  punctuation only makes it read as "Svarat: 5, 83 % från …. Visa listan". */}
              <span className="dashboard-funnel__label">
                <span className="truncate">{stepLabel(step.key, last)}</span>
                <span className="visually-hidden">:</span>{' '}
                <span className="dashboard-funnel__value">{formatCount(step.count)}</span>
              </span>
              <span className="dashboard-bars__track" aria-hidden="true">
                {step.count > 0 && (
                  <span
                    className="dashboard-bars__fill"
                    style={{ width: `${(step.count / top) * 100}%` }}
                  />
                )}
              </span>
              {data.enough_data && step.key !== 'contacted' && (
                <span className="dashboard-funnel__rates">
                  <span className="visually-hidden">,</span>{' '}
                  {t('dashboard.funnel.rates', {
                    previous: formatPercent(step.of_previous),
                    top: formatPercent(step.of_top),
                  })}
                </span>
              )}
              <span className="visually-hidden">.</span>{' '}
              <span className="visually-hidden">{t('dashboard.funnel.showList')}</span>
            </button>
          </li>
        ))}
      </ol>
    );
  }

  return (
    <section className="dashboard-card" aria-labelledby={headingId}>
      <header className="dashboard-card__header">
        <h2 id={headingId} className="dashboard-card__title">
          {t('dashboard.funnel.title')}
        </h2>
        <div className="dashboard-card__controls">
          <div
            className="dashboard-segmented"
            role="group"
            aria-label={t('dashboard.funnel.countBy')}
          >
            {FUNNEL_UNITS.map((unit) => (
              <button
                key={unit}
                type="button"
                className="button"
                aria-pressed={options.unit === unit}
                onClick={() => onUnit(unit)}
              >
                {t(UNIT_LABELS[unit])}
              </button>
            ))}
          </div>
          <label className="dashboard-toggle">
            <input
              type="checkbox"
              checked={options.inbound}
              onChange={(event) => onInbound(event.target.checked)}
            />
            {t('dashboard.funnel.inbound')}
          </label>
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
      {/* The definition (docs/metrics.md): a deal moved back or lost still counts. */}
      <p className="dashboard-card__note">{t('dashboard.funnel.definition')}</p>
      {body()}
      {data && top > 0 && !data.enough_data && (
        <p className="dashboard-card__note" role="status">
          {t('dashboard.funnel.tooLittleData', { min: data.min_units })}
        </p>
      )}
      {open && data && (
        <FunnelUnitsSheet
          slug={slug}
          filters={filters}
          options={options}
          step={open}
          title={stepLabel(open.key, last)}
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}

interface FunnelUnitsSheetProps {
  slug: string;
  filters: DashboardFilters;
  options: FunnelOptions;
  step: FunnelStep;
  title: string;
  onClose: () => void;
}

/** The companies (or contacts) of a step, each linked to its record. */
function FunnelUnitsSheet({ slug, filters, options, step, title, onClose }: FunnelUnitsSheetProps) {
  const { t } = useTranslation();
  const units = useQuery({
    queryKey: [...funnelKey(slug, 'funnel-units', filters, options), step.key],
    queryFn: () => fetchFunnelUnits(slug, filters, options, step.key),
  });
  const heading = t('dashboard.funnel.unitsTitle', { step: title, count: step.count });
  return (
    <Sheet title={heading} variant="side" onClose={onClose}>
      {units.isPending && <p>{t('common.loading')}</p>}
      {units.isError && <p role="alert">{t('dashboard.error')}</p>}
      {units.data && units.data.units.length === 0 && <p>{t('dashboard.funnel.noUnits')}</p>}
      {units.data && units.data.units.length > 0 && (
        <ul className="dashboard-units">
          {units.data.units.map((unit) => (
            <li key={`${unit.type}:${unit.id}`}>
              <Link
                to={orgPath(
                  slug,
                  `/${unit.type === 'company' ? 'companies' : 'people'}/${unit.id}`,
                )}
              >
                {unit.name || t('dashboard.funnel.unnamed')}
              </Link>
              {unit.inbound && (
                <span className="dashboard-card__badge">{t('dashboard.funnel.inboundBadge')}</span>
              )}
            </li>
          ))}
        </ul>
      )}
      {units.data?.truncated && (
        <p className="dashboard-card__note">
          {t('dashboard.funnel.truncated', {
            shown: units.data.units.length,
            total: units.data.total,
          })}
        </p>
      )}
    </Sheet>
  );
}
