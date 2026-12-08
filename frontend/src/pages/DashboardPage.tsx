import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import {
  dashboardKey,
  type DashboardFilters,
  fetchKpis,
  fetchOverdueByMember,
  fetchPipelineByStage,
} from '@/api/dashboard';
import { usePipelines } from '@/api/deals';
import { fetchAssignable } from '@/api/members';
import { PageHeader } from '@/components/shell/PageHeader';
import { FilterBar } from '@/features/dashboard/FilterBar';
import { KpiTiles } from '@/features/dashboard/KpiTiles';
import { OverdueByMemberTable } from '@/features/dashboard/OverdueByMemberTable';
import { PipelineByStageChart } from '@/features/dashboard/PipelineByStageChart';
import {
  dealsForStageUrl,
  followUpsUrl,
  PARAMS,
  stateFrom,
  withParam,
} from '@/features/dashboard/urlState';
import { DealDialog } from '@/features/deals/DealDialog';
import { useOrg } from '@/org/useOrg';

import '@/features/dashboard/dashboard.css';

/**
 * **Översikt** (#97): the filter bar (Pipeline, Period, Ansvarig; in the URL), the KPI
 * tiles, Pipeline per steg and Försenade uppföljningar per användare. Every number is an
 * aggregate from the server; the period only changes "Vunnet i perioden".
 */
export function DashboardPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const state = stateFrom(searchParams);
  const { filters } = state;
  const [creating, setCreating] = useState(false);

  function setParam(name: string, value: string, fallback: string) {
    setSearchParams((previous) => withParam(previous, name, value, fallback), { replace: true });
  }

  const pipelines = usePipelines();
  const members = useQuery({
    queryKey: ['org', slug, 'members', 'assignable'],
    // The shape the other users of this key cache (DealForm, MemberPicker, …).
    queryFn: () => fetchAssignable(slug),
    select: (data) => data.members,
  });

  // The period applies to the tiles only; the widgets keep their answers when it changes.
  const current: DashboardFilters = { ...filters, period: 'this_month', from: null, to: null };
  const customIncomplete = filters.period === 'custom' && !(filters.from && filters.to);
  const kpis = useQuery({
    queryKey: dashboardKey(slug, 'kpis', filters),
    queryFn: () => fetchKpis(slug, filters),
    placeholderData: keepPreviousData,
    enabled: !customIncomplete,
  });
  const pipeline = useQuery({
    queryKey: dashboardKey(slug, 'pipeline', current),
    queryFn: () => fetchPipelineByStage(slug, current),
    placeholderData: keepPreviousData,
  });
  const overdue = useQuery({
    queryKey: dashboardKey(slug, 'overdue-by-member', current),
    queryFn: () => fetchOverdueByMember(slug, current),
    placeholderData: keepPreviousData,
  });
  const failed = kpis.isError || pipeline.isError || overdue.isError;

  return (
    <div className="dashboard-page">
      <PageHeader title={t('dashboard.title')} />
      <FilterBar
        state={state}
        pipelineId={filters.pipelineId ?? pipeline.data?.pipeline?.id ?? null}
        pipelines={pipelines.data ?? []}
        members={members.data ?? []}
        onChange={setParam}
      />
      {customIncomplete && (
        <p className="dashboard-page__notice" role="status">
          {t('dashboard.filters.customIncomplete')}
        </p>
      )}
      {failed && (
        <p className="dashboard-page__notice" role="alert">
          {t('dashboard.error')}
        </p>
      )}
      <KpiTiles
        kpis={customIncomplete ? undefined : kpis.data}
        followUpsHref={followUpsUrl(slug, filters.owner)}
      />
      <div className="dashboard-grid">
        <PipelineByStageChart
          data={pipeline.data}
          measure={state.measure}
          showClosed={state.showClosed}
          asTable={state.asTable}
          stageHref={(stage) => dealsForStageUrl(slug, stage, filters.owner)}
          onMeasure={(value) => setParam(PARAMS.measure, value, 'antal')}
          onShowClosed={(on) => setParam(PARAMS.closed, on ? '1' : '', '')}
          onAsTable={(on) => setParam(PARAMS.table, on ? '1' : '', '')}
          onCreateDeal={() => setCreating(true)}
        />
        <OverdueByMemberTable data={overdue.data} slug={slug} />
      </div>
      {creating && (
        <DealDialog
          onClose={() => {
            setCreating(false);
            void queryClient.invalidateQueries({ queryKey: ['org', slug, 'dashboard'] });
          }}
        />
      )}
    </div>
  );
}
