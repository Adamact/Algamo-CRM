import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type Task, type TaskBucket, useTasks } from '@/api/tasks';
import { TaskRow } from '@/features/tasks/TaskRow';
import { openTaskDialog } from '@/features/tasks/taskStore';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import '@/features/tasks/tasks.css';
import { Can } from '@/org/Can';
import { usePermission } from '@/org/usePermission';

const BUCKETS = [
  { bucket: 'overdue', key: 'tasks.buckets.overdue' },
  { bucket: 'today', key: 'tasks.buckets.today' },
  { bucket: 'upcoming', key: 'tasks.buckets.upcoming' },
  { bucket: 'no_date', key: 'tasks.buckets.noDate' },
] as const satisfies readonly { bucket: TaskBucket; key: string }[];

const TABS = { mine: 'tasks.tabs.mine', all: 'tasks.tabs.all' } as const;
type Tab = keyof typeof TABS;

/** Klara shows the tasks completed in the last 30 days. */
const DONE_DAYS = 30;

function byCompletedDesc(a: Task, b: Task): number {
  return (b.completed_at ?? '').localeCompare(a.completed_at ?? '');
}

/**
 * Uppgifter (#41, #94): the tabs Mina uppgifter and Alla, with open tasks grouped Försenade,
 * I dag, Kommande and Utan datum, and Klara (the last 30 days) collapsed below them.
 */
export function MyTasksPage() {
  const { t } = useTranslation();
  // The tab says "Uppgifter · <organisation>" like every other page (its header is its own).
  useDocumentTitle(t('tasks.pageTitle'));
  const isAdmin = usePermission('members.manage');
  const [tab, setTab] = useState<Tab>('mine');
  const [inactiveOnly, setInactiveOnly] = useState(false);
  const orphaned = tab === 'all' && isAdmin && inactiveOnly;
  const tasks = useTasks({
    assignee: orphaned ? 'inactive' : tab === 'mine' ? 'me' : 'all',
    doneDays: DONE_DAYS,
  });
  const items = tasks.data ?? [];
  const open = items.filter((task) => task.status !== 'done');
  const done = items.filter((task) => task.status === 'done').sort(byCompletedDesc);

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
      <div className="tasks-page__tabs" role="tablist">
        {(Object.keys(TABS) as Tab[]).map((value) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={tab === value}
            onClick={() => setTab(value)}
          >
            {t(TABS[value])}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="tasks-page__panel">
        {tab === 'all' && isAdmin && (
          <div className="tasks-page__filters">
            <label>
              <input
                type="checkbox"
                checked={inactiveOnly}
                onChange={(event) => setInactiveOnly(event.target.checked)}
              />{' '}
              {t('tasks.inactiveFilter')}
            </label>
          </div>
        )}
        {tasks.isPending ? (
          <p>{t('common.loading')}</p>
        ) : tasks.isError ? (
          <p role="alert">{t('errors.generic')}</p>
        ) : (
          <>
            {open.length === 0 && <p className="record-page__muted">{t('tasks.empty')}</p>}
            {BUCKETS.map(({ bucket, key }) => {
              const group = open.filter((task) => task.bucket === bucket);
              if (group.length === 0) return null;
              return (
                <section key={bucket} aria-label={t(key)} className="tasks-page__bucket">
                  <h2
                    className={
                      bucket === 'overdue' ? 'tasks__group tasks__due--overdue' : 'tasks__group'
                    }
                  >
                    {t(key)} <span className="record-page__muted">{group.length}</span>
                  </h2>
                  <ul className="tasks__list">
                    {group.map((task) => (
                      <TaskRow key={task.id} task={task} />
                    ))}
                  </ul>
                </section>
              );
            })}
            {done.length > 0 && (
              <details className="tasks-page__bucket tasks-page__done">
                <summary className="tasks__group" title={t('tasks.doneHint')}>
                  {t('tasks.buckets.done')}{' '}
                  <span className="record-page__muted">{done.length}</span>
                </summary>
                <ul className="tasks__list" aria-label={t('tasks.doneHint')}>
                  {done.map((task) => (
                    <TaskRow key={task.id} task={task} />
                  ))}
                </ul>
              </details>
            )}
          </>
        )}
      </div>
    </div>
  );
}
