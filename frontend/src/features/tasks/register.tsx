import { useEffect } from 'react';

import {
  registerTimelineRenderer,
  type TimelineRendererProps,
} from '@/components/timeline/renderers';
import { registerTimelineChip } from '@/components/timeline/TimelineFilters';
import { actorName, TimelineRow } from '@/components/timeline/TimelineItem';
import {
  registerRecordHeaderAction,
  registerRecordTab,
  type RecordTabProps,
} from '@/features/record-page/recordTabs';
import i18n from '@/i18n';
import { formatDate } from '@/lib/format';

import { registerTaskCommands } from './taskCommands';
import { TasksTab } from './TasksTab';
import { setTaskContext } from './taskStore';

type Translate = (key: string, options?: Record<string, unknown>) => string;
const translate: Translate = (key, options) => (i18n.t as unknown as Translate)(key, options);

/** Keeps "Ny uppgift" in ⌘K prefilled with the open record; renders nothing. */
function TaskContextBinder({ entity, record }: RecordTabProps) {
  useEffect(() => {
    setTaskContext({ entity, record });
    return () => setTaskContext(null);
  }, [entity, record]);
  return null;
}

type TaskEvent =
  | 'created'
  | 'completed'
  | 'reopened'
  | 'due_date'
  | 'reassigned'
  | 'deleted'
  | 'restored'
  | 'linked';

interface TaskPayload {
  task_id: string;
  event: TaskEvent;
  title: string;
  /** `due_date`: the new date, null when it was removed. */
  due_date?: string | null;
  /** `reassigned`: the new assignee, null for nobody. */
  assignee_user_id?: string | null;
  assignee_name?: string | null;
}

/** The sentence key of an event; a removed date or assignee has its own. */
function sentenceKey(payload: TaskPayload): string {
  if (payload.event === 'due_date' && !payload.due_date) return 'tasks.timeline.dueDateRemoved';
  if (payload.event === 'reassigned' && !payload.assignee_user_id) {
    return 'tasks.timeline.unassigned';
  }
  const keys: Record<TaskEvent, string> = {
    created: 'tasks.timeline.created',
    completed: 'tasks.timeline.completed',
    reopened: 'tasks.timeline.reopened',
    due_date: 'tasks.timeline.dueDate',
    reassigned: 'tasks.timeline.reassigned',
    deleted: 'tasks.timeline.deleted',
    restored: 'tasks.timeline.restored',
    linked: 'tasks.timeline.linked',
  };
  return keys[payload.event] ?? 'tasks.timeline.changed';
}

/**
 * A task's event on a linked record (#95), e.g. "Anna skapade uppgiften {titel}",
 * "Anna ändrade förfallodatum för uppgiften {titel} till {datum}" or "Uppgiften {titel}
 * kopplades hit". The task's other changes are in its own history.
 */
function TaskTimelineItem({ item, context }: TimelineRendererProps) {
  const payload = item.payload as unknown as TaskPayload;
  const sentence = translate(sentenceKey(payload), {
    name: actorName(item.actor, item.source),
    title: payload.title,
    date: payload.due_date ? formatDate(payload.due_date) : '',
    assignee: payload.assignee_name ?? translate('tasks.timeline.unknownAssignee'),
  });
  return <TimelineRow item={item} context={context} sentence={sentence} />;
}

// Uppgifter (#41): the record tab, its timeline items and chip, and the ⌘K commands.
registerRecordTab({
  id: 'tasks',
  entityTypes: ['company', 'person', 'deal'],
  labelKey: 'tasks.tab',
  order: 20,
  component: TasksTab,
});
registerRecordHeaderAction({
  id: 'task-context',
  entityTypes: ['company', 'person', 'deal'],
  render: (props) => <TaskContextBinder {...props} />,
});
registerTimelineRenderer('task', TaskTimelineItem);
registerTimelineChip({
  id: 'tasks',
  labelKey: 'timeline.filters.tasks',
  kinds: ['task'],
  order: 30,
});
registerTaskCommands();
