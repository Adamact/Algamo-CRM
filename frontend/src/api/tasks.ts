import { useQuery, useQueryClient } from '@tanstack/react-query';

import { followUpsKey } from '@/api/followUps';
import { notificationSummaryKey } from '@/api/notifications';
import type { RecordEntity } from '@/api/patchRecord';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export type TaskStatus = 'todo' | 'in_progress' | 'done';
export type TaskBucket = 'overdue' | 'today' | 'upcoming' | 'no_date';

export interface TaskLink {
  id: string;
  entity_type: RecordEntity;
  record_id: string;
  name: string | null;
  deleted: boolean;
}

export interface Task {
  id: string;
  title: string;
  description: string | null;
  due_date: string | null;
  status: TaskStatus;
  bucket: TaskBucket;
  assignee_user_id: string | null;
  assignee: { id: string; name: string; active: boolean } | null;
  completed_at: string | null;
  links: TaskLink[];
  created_at: string;
  updated_at: string;
}

export interface TaskQuery {
  target?: { entity: RecordEntity; id: string };
  assignee?: 'me' | 'all' | 'inactive';
  status?: 'open' | 'done';
  /** Keep only the done tasks completed in the last N days. */
  doneDays?: number;
}

const TARGET_PARAM: Record<RecordEntity, string> = {
  company: 'company_id',
  person: 'person_id',
  deal: 'deal_id',
};

export function useTasks(query: TaskQuery) {
  const { organization } = useOrg();
  const params = new URLSearchParams();
  if (query.target) params.set(TARGET_PARAM[query.target.entity], query.target.id);
  if (query.assignee) params.set('assignee', query.assignee);
  if (query.status) params.set('status', query.status);
  if (query.doneDays) params.set('done_days', String(query.doneDays));
  return useQuery({
    queryKey: ['org', organization.slug, 'tasks', params.toString()],
    queryFn: () => api<{ tasks: Task[] }>(orgPath(organization.slug, `/tasks?${params}`)),
    select: (data) => data.tasks,
  });
}

/** After a task changes: every task list and every timeline. */
export function useRefreshTasks() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'tasks'] }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'timeline'] }),
      // The Uppgifter section of Följ upp idag (#95).
      queryClient.invalidateQueries({ queryKey: [...followUpsKey(organization.slug), 'queue'] }),
      // The Uppgifter badge in the sidebar (#96).
      queryClient.invalidateQueries({ queryKey: notificationSummaryKey(organization.slug) }),
    ]);
}

export type NewTask = {
  title: string;
  description?: string | null;
  due_date?: string | null;
  assignee_user_id?: string | null;
  links: { entity_type: RecordEntity; id: string }[];
};

export function createTask(slug: string, body: NewTask): Promise<{ task: Task }> {
  return api(orgPath(slug, '/tasks'), { method: 'POST', json: body });
}

export function setTaskDone(slug: string, id: string, done: boolean): Promise<{ task: Task }> {
  return api(orgPath(slug, `/tasks/${encodeURIComponent(id)}/${done ? 'complete' : 'reopen'}`), {
    method: 'POST',
  });
}

export function patchTask(
  slug: string,
  id: string,
  changes: { field: string; expected: unknown; value: unknown }[],
): Promise<{ task: Task }> {
  return api(orgPath(slug, `/tasks/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: { changes },
  });
}

export function deleteTask(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/tasks/${encodeURIComponent(id)}`), { method: 'DELETE' });
}
