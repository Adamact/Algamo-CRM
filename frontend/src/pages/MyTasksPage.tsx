import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type TaskBucket, useTasks } from '@/api/tasks';
import { TaskRow } from '@/features/tasks/TaskRow';
import { openTaskDialog } from '@/features/tasks/taskStore';
import '@/features/tasks/tasks.css';
import { Can } from '@/org/Can';
import { usePermission } from '@/org/usePermission';

const BUCKETS: { bucket: TaskBucket; key: string }[] = [
  { bucket: 'overdue', key: 'tasks.buckets.overdue' },
  { bucket: 'today', key: 'tasks.buckets.today' },
  { bucket: 'upcoming', key: 'tasks.buckets.upcoming' },
  { bucket: 'no_date', key: 'tasks.buckets.noDate' },
];

type Scope = 'me' | 'all' | 'inactive';

/** Mina uppgifter (#41): open tasks grouped Försenade, I dag, Kommande, Utan datum. */
export function MyTasksPage() {
  const { t } = useTranslation();
  const text = t as unknown as (key: string) => string;
  const isAdmin = usePermission('members.manage');
  const [scope, setScope] = useState<Scope>('me');
  const tasks = useTasks({ assignee: scope, status: 'open' });
  const items = tasks.data ?? [];

  return (
    <div className="tasks-page">
      <header className="record-table__header">
        <h1 className="page-header__title">{t('tasks.pageTitle')}</h1>
        <Can permission="records.write">
          <button
            type="button"
            className="button button--primary"
            onClick={() => openTaskDialog(null)}
          >
            {t('tasks.new')}
          </button>
        </Can>
      </header>
      <div className="tasks-page__filters">
        <label>
          <input
            type="checkbox"
            checked={scope === 'all'}
            onChange={(event) => setScope(event.target.checked ? 'all' : 'me')}
          />{' '}
          {t('tasks.showAll')}
        </label>
        {isAdmin && (
          <label>
            <input
              type="checkbox"
              checked={scope === 'inactive'}
              onChange={(event) => setScope(event.target.checked ? 'inactive' : 'me')}
            />{' '}
            {t('tasks.inactiveFilter')}
          </label>
        )}
      </div>
      {tasks.isPending ? (
        <p>{t('common.loading')}</p>
      ) : tasks.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : items.length === 0 ? (
        <p className="record-page__muted">{t('tasks.empty')}</p>
      ) : (
        BUCKETS.map(({ bucket, key }) => {
          const group = items.filter((task) => task.bucket === bucket);
          if (group.length === 0) return null;
          return (
            <section key={bucket} aria-label={text(key)} className="tasks-page__bucket">
              <h2
                className={
                  bucket === 'overdue' ? 'tasks__group tasks__due--overdue' : 'tasks__group'
                }
              >
                {text(key)} <span className="record-page__muted">{group.length}</span>
              </h2>
              <ul className="tasks__list">
                {group.map((task) => (
                  <TaskRow key={task.id} task={task} />
                ))}
              </ul>
            </section>
          );
        })
      )}
    </div>
  );
}
