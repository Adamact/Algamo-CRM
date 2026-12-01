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

interface TaskPayload {
  task_id: string;
  event: 'created' | 'completed';
  title: string;
}

/** "Anna skapade uppgiften {titel}" / "Anna slutförde uppgiften {titel}". */
function TaskTimelineItem({ item, context }: TimelineRendererProps) {
  const payload = item.payload as unknown as TaskPayload;
  const key = payload.event === 'completed' ? 'tasks.timeline.completed' : 'tasks.timeline.created';
  const sentence = translate(key, { name: actorName(item.actor), title: payload.title });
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
