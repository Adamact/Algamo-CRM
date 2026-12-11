import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { Pipeline } from '@/api/deals';
import type { AssignableMember } from '@/api/members';

import { type DashboardState, PARAMS, type PeriodParam, PERIODS } from './urlState';

const PERIOD_LABELS = {
  'denna-manad': 'dashboard.filters.periods.thisMonth',
  'forra-manaden': 'dashboard.filters.periods.lastMonth',
  'detta-kvartal': 'dashboard.filters.periods.thisQuarter',
  'i-ar': 'dashboard.filters.periods.thisYear',
  'senaste-12-manaderna': 'dashboard.filters.periods.last12Months',
  anpassad: 'dashboard.filters.periods.custom',
} as const satisfies Record<PeriodParam, string>;

interface FilterBarProps {
  state: DashboardState;
  /** The pipeline the answers are for (the default one until the user picks another). */
  pipelineId: string | null;
  pipelines: Pipeline[];
  members: AssignableMember[];
  /** Set a URL parameter; `fallback` is its default, which leaves the URL. */
  onChange: (name: string, value: string, fallback: string) => void;
}

/** The shared filter bar of Översikt (#97): Pipeline, Period and Ansvarig, kept in the URL. */
export function FilterBar({ state, pipelineId, pipelines, members, onChange }: FilterBarProps) {
  const { t } = useTranslation();
  const pipelineField = useId();
  const periodField = useId();
  const fromField = useId();
  const toField = useId();
  const ownerField = useId();
  const custom = state.periodParam === 'anpassad';
  const ownerKnown =
    state.ownerParam === 'alla' ||
    state.ownerParam === 'jag' ||
    members.some((member) => member.id === state.ownerParam);
  const defaultPipeline = pipelines.find((p) => p.is_default)?.id ?? pipelines[0]?.id ?? '';

  return (
    <form
      className="dashboard-filters"
      role="search"
      aria-label={t('dashboard.filters.label')}
      onSubmit={(event) => event.preventDefault()}
    >
      {pipelines.length > 0 && (
        <div className="dashboard-filters__field">
          <label htmlFor={pipelineField}>{t('dashboard.filters.pipeline')}</label>
          <select
            id={pipelineField}
            value={pipelineId ?? defaultPipeline}
            onChange={(event) => onChange(PARAMS.pipeline, event.target.value, defaultPipeline)}
          >
            {pipelines.map((pipeline) => (
              <option key={pipeline.id} value={pipeline.id}>
                {pipeline.name}
              </option>
            ))}
          </select>
        </div>
      )}
      <div className="dashboard-filters__field">
        <label htmlFor={periodField}>{t('dashboard.filters.period')}</label>
        <select
          id={periodField}
          value={state.periodParam}
          onChange={(event) => onChange(PARAMS.period, event.target.value, 'denna-manad')}
        >
          {(Object.keys(PERIODS) as PeriodParam[]).map((value) => (
            <option key={value} value={value}>
              {t(PERIOD_LABELS[value])}
            </option>
          ))}
        </select>
      </div>
      {custom && (
        <>
          <div className="dashboard-filters__field">
            <label htmlFor={fromField}>{t('dashboard.filters.from')}</label>
            <input
              id={fromField}
              type="date"
              value={state.filters.from ?? ''}
              max={state.filters.to ?? undefined}
              onChange={(event) => onChange(PARAMS.from, event.target.value, '')}
            />
          </div>
          <div className="dashboard-filters__field">
            <label htmlFor={toField}>{t('dashboard.filters.to')}</label>
            <input
              id={toField}
              type="date"
              value={state.filters.to ?? ''}
              min={state.filters.from ?? undefined}
              onChange={(event) => onChange(PARAMS.to, event.target.value, '')}
            />
          </div>
        </>
      )}
      <div className="dashboard-filters__field">
        <label htmlFor={ownerField}>{t('dashboard.filters.owner')}</label>
        <select
          id={ownerField}
          value={state.ownerParam}
          onChange={(event) => onChange(PARAMS.owner, event.target.value, 'alla')}
        >
          <option value="alla">{t('dashboard.filters.ownerAll')}</option>
          <option value="jag">{t('dashboard.filters.ownerMe')}</option>
          {members.map((member) => (
            <option key={member.id} value={member.id}>
              {member.name}
            </option>
          ))}
          {!ownerKnown && (
            <option value={state.ownerParam}>{t('dashboard.filters.ownerOther')}</option>
          )}
        </select>
      </div>
    </form>
  );
}
