import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { setTaskDone, type Task, useRefreshTasks } from '@/api/tasks';
import { RecordChip } from '@/features/record-page/RelatedList';
import { formatDate } from '@/lib/format';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

/** One task: a checkbox to complete it, title, due date (red when overdue), assignee and
 * link chips. A Läsare sees it read-only. */
export function TaskRow({ task, showLinks = true }: { task: Task; showLinks?: boolean }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshTasks();
  const canWrite = usePermission('records.write');
  const [busy, setBusy] = useState(false);
  const done = task.status === 'done';

  async function toggle() {
    setBusy(true);
    try {
      await setTaskDone(organization.slug, task.id, !done);
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className={`tasks__row${done ? ' tasks__row--done' : ''}`}>
      <input
        type="checkbox"
        className="tasks__check"
        checked={done}
        disabled={!canWrite || busy}
        aria-label={
          done
            ? t('tasks.reopen', { title: task.title })
            : t('tasks.complete', { title: task.title })
        }
        onChange={() => void toggle()}
      />
      <div className="tasks__body">
        <span className="tasks__title">{task.title}</span>
        <span className="tasks__meta">
          {task.due_date && (
            <span
              className={
                task.bucket === 'overdue' ? 'tasks__due tasks__due--overdue' : 'tasks__due'
              }
            >
              {task.bucket === 'overdue'
                ? t('tasks.overdueOn', { date: formatDate(task.due_date) })
                : formatDate(task.due_date)}
            </span>
          )}
          {task.assignee && (
            <span className="record-page__muted">
              {task.assignee.active
                ? task.assignee.name
                : t('tasks.inactiveAssignee', { name: task.assignee.name })}
            </span>
          )}
        </span>
        {task.description && <p className="tasks__description">{task.description}</p>}
        {showLinks && task.links.length > 0 && (
          <span className="tasks__links">
            {task.links.map((link) =>
              link.deleted ? (
                // A record in the Papperskorg: named, not clickable (#41).
                <span key={link.id} className="tag-picker__chip record-page__chip">
                  {t('records.deletedName', { name: link.name ?? '' })}
                </span>
              ) : (
                <RecordChip
                  key={link.id}
                  entity={link.entity_type}
                  link={{ id: link.record_id, name: link.name, deleted: false }}
                />
              ),
            )}
          </span>
        )}
      </div>
    </li>
  );
}
