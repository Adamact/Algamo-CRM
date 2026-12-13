import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import {
  dashboardKey,
  type DashboardFilters,
  fetchFunnel,
  fetchKpis,
  fetchLeadSources,
  fetchOverdueByMember,
  fetchPipelineByStage,
  fetchReplyRate,
  funnelKey,
  type PipelineByStage,
} from '@/api/dashboard';
import { usePipelines } from '@/api/deals';
import { useGoalWidgets } from '@/api/goals';
import { useAssignableMembers } from '@/api/members';
import { PageHeader } from '@/components/shell/PageHeader';
import { FilterBar } from '@/features/dashboard/FilterBar';
import { FunnelChart } from '@/features/dashboard/FunnelChart';
import { GoalWidgets } from '@/features/dashboard/GoalWidget';
import { KpiTiles } from '@/features/dashboard/KpiTiles';
import { LeadSourceTable } from '@/features/dashboard/LeadSourceTable';
import { OverdueByMemberTable } from '@/features/dashboard/OverdueByMemberTable';
import { PipelineByStageChart } from '@/features/dashboard/PipelineByStageChart';
import { ReplyRateWidgets } from '@/features/dashboard/ReplyRateWidgets';
import {
  dealsForStageUrl,
  followUpsUrl,
  PARAMS,
  stateFrom,
  withParam,
} from '@/features/dashboard/urlState';
import { DealDialog } from '@/features/deals/DealDialog';
import { localizeNamed } from '@/lib/systemValues';
import { useOrg } from '@/org/useOrg';

import '@/features/dashboard/dashboard.css';

/**
 * **Översikt** (#97): the filter bar (Pipeline, Period, Ansvarig; in the URL), the KPI
 * tiles, Pipeline per steg and Försenade uppföljningar per användare; then the funnel
 * (#98): Tratt, Svar and Per källa. Every number is an aggregate from the server; the
 * period changes "Vunnet i perioden" and the funnel widgets, whose Ansvarig is the sender
 * of the first outreach. Then one widget per goal (#99), which has its own pipeline and
 * period, so the filter bar does not change it.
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
  const members = useAssignableMembers();

  // The period applies to the tiles only; the widgets keep their answers when it changes.
  const current: DashboardFilters = { ...filters, period: 'this_month', from: null, to: null };
  const customIncomplete = filters.period === 'custom' && !(filters.from && filters.to);
  const kpis = useQuery({
    queryKey: dashboardKey(slug, 'kpis', filters),
    queryFn: () => fetchKpis(slug, filters),
    placeholderData: keepPreviousData,
    enabled: !customIncomplete,
  });
  // Seeded pipeline and stage names in the UI language (#134).
  const localizeByStage = useCallback(
    (data: PipelineByStage): PipelineByStage => ({
      ...data,
      pipeline: data.pipeline && localizeNamed(t, data.pipeline),
      stages: data.stages.map((stage) => localizeNamed(t, stage)),
    }),
    [t],
  );
  const pipeline = useQuery({
    queryKey: dashboardKey(slug, 'pipeline', current),
    queryFn: () => fetchPipelineByStage(slug, current),
    placeholderData: keepPreviousData,
    select: localizeByStage,
  });
  const overdue = useQuery({
    queryKey: dashboardKey(slug, 'overdue-by-member', current),
    queryFn: () => fetchOverdueByMember(slug, current),
    placeholderData: keepPreviousData,
  });
  const { funnel: funnelOptions } = state;
  const funnel = useQuery({
    queryKey: funnelKey(slug, 'funnel', filters, funnelOptions),
    queryFn: () => fetchFunnel(slug, filters, funnelOptions),
    placeholderData: keepPreviousData,
    enabled: !customIncomplete,
  });
  const replies = useQuery({
    queryKey: funnelKey(slug, 'reply-rate', filters, funnelOptions),
    queryFn: () => fetchReplyRate(slug, filters, funnelOptions),
    placeholderData: keepPreviousData,
    enabled: !customIncomplete,
  });
  const sources = useQuery({
    queryKey: funnelKey(slug, 'lead-sources', filters, funnelOptions),
    queryFn: () => fetchLeadSources(slug, filters, funnelOptions),
    placeholderData: keepPreviousData,
    enabled: !customIncomplete,
  });
  const goals = useGoalWidgets();
  const failed =
    goals.isError ||
    kpis.isError ||
    pipeline.isError ||
    overdue.isError ||
    funnel.isError ||
    replies.isError ||
    sources.isError;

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
      <div className="dashboard-grid">
        <FunnelChart
          data={customIncomplete ? undefined : funnel.data}
          slug={slug}
          filters={filters}
          options={funnelOptions}
          onUnit={(unit) => setParam(PARAMS.unit, unit === 'contact' ? 'kontakt' : '', '')}
          onInbound={(on) => setParam(PARAMS.inbound, on ? '1' : '', '')}
        />
        <ReplyRateWidgets data={customIncomplete ? undefined : replies.data} />
      </div>
      <LeadSourceTable data={customIncomplete ? undefined : sources.data} />
      <GoalWidgets goals={goals.data} />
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
