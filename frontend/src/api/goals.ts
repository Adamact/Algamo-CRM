import { useQuery } from '@tanstack/react-query';

import type { CurrencyCount } from '@/api/dashboard';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/* Mål (#99): Inställningar → Mål and the goal widgets on Översikt. */

export interface Goal {
  id: string;
  name: string;
  /** Null: every pipeline. */
  pipeline_id: string | null;
  /** Inclusive dates, `YYYY-MM-DD`. */
  period_start: string;
  period_end: string;
  target_amount_minor: number;
  currency: string;
  include_in_kind: boolean;
  show_on_dashboard: boolean;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export type GoalInput = Partial<
  Pick<
    Goal,
    | 'name'
    | 'pipeline_id'
    | 'period_start'
    | 'period_end'
    | 'target_amount_minor'
    | 'include_in_kind'
    | 'show_on_dashboard'
  >
>;

export interface GoalSegments {
  money: number;
  product: number;
  service: number;
  discount: number;
}

export interface SecuredDeal {
  deal_id: string;
  name: string;
  company_name: string | null;
  value_minor: number;
  closed_on: string;
}

export interface GoalProgress {
  id: string;
  name: string;
  pipeline: { id: string; name: string } | null;
  period_start: string;
  period_end: string;
  currency: string;
  target_minor: number;
  include_in_kind: boolean;
  secured_minor: number;
  segments: GoalSegments;
  in_pipeline_minor: number;
  /** Whole percent, above 100 when the goal is exceeded. */
  percent: number;
  remaining_minor: number;
  status: 'upcoming' | 'active' | 'ended';
  /** Days left including today while the period runs. */
  days_left: number | null;
  latest: SecuredDeal[];
  other_currency: CurrencyCount[];
}

export function goalsKey(slug: string) {
  return ['org', slug, 'goals'] as const;
}

export function goalWidgetsKey(slug: string) {
  return ['org', slug, 'dashboard', 'goals'] as const;
}

export function useGoals(includeArchived: boolean) {
  const { organization } = useOrg();
  const slug = organization.slug;
  return useQuery({
    queryKey: [...goalsKey(slug), includeArchived],
    queryFn: () =>
      api<{ goals: Goal[]; can_edit: boolean }>(
        orgPath(slug, `/settings/goals${includeArchived ? '?include_archived=true' : ''}`),
      ),
  });
}

export function useGoalWidgets() {
  const { organization } = useOrg();
  const slug = organization.slug;
  return useQuery({
    queryKey: goalWidgetsKey(slug),
    queryFn: () => api<{ today: string; goals: GoalProgress[] }>(orgPath(slug, '/dashboard/goals')),
    select: (data) => data.goals,
  });
}

export function createGoal(slug: string, body: GoalInput): Promise<{ goal: Goal }> {
  return api(orgPath(slug, '/settings/goals'), { method: 'POST', json: body });
}

export function updateGoal(
  slug: string,
  id: string,
  body: GoalInput & { expected_updated_at: string },
): Promise<{ goal: Goal }> {
  return api(orgPath(slug, `/settings/goals/${id}`), { method: 'PATCH', json: body });
}

export function archiveGoal(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/settings/goals/${id}`), { method: 'DELETE' });
}

export function restoreGoal(slug: string, id: string): Promise<{ goal: Goal }> {
  return api(orgPath(slug, `/settings/goals/${id}/restore`), { method: 'POST' });
}
