import { useId } from 'react';

import type { Task } from '@/api/tasks';
import { TaskRow } from '@/features/tasks/TaskRow';

import '@/features/tasks/tasks.css';

interface TaskQueueSectionProps {
  label: string;
  count: number;
  tasks: Task[];
}

/**
 * **Uppgifter** in Följ upp idag (#95): open tasks due today or before, each with its
 * linked records ("(borttagen)" when in the Papperskorg) and the complete checkbox of
 * Uppgifter (#94). Completing one refreshes the queue, the record tabs and the timelines.
 * Not part of the follow-up keyboard navigation or the bulk selection.
 */
export function TaskQueueSection({ label, count, tasks }: TaskQueueSectionProps) {
  const headingId = useId();
  return (
    <section className="queue-section queue-section--tasks" aria-labelledby={headingId}>
      <div className="queue-section__header">
        <h2 id={headingId} className="queue-section__title">
          {label} <span className="queue-section__count">{count}</span>
        </h2>
      </div>
      <ul className="tasks__list queue-section__tasks">
        {tasks.map((task) => (
          <TaskRow key={task.id} task={task} />
        ))}
      </ul>
    </section>
  );
}
