import { useTranslation } from 'react-i18next';

import { useTasks } from '@/api/tasks';
import type { RecordTabProps } from '@/features/record-page/recordTabs';
import { Can } from '@/org/Can';

import { TaskRow } from './TaskRow';
import { openTaskDialog } from './taskStore';
import './tasks.css';

/** "Uppgifter" on a record page (#41): Att göra, then Klara. */
export function TasksTab({ entity, record }: RecordTabProps) {
  const { t } = useTranslation();
  const tasks = useTasks({ target: { entity, id: record.id } });
  const open = (tasks.data ?? []).filter((task) => task.status !== 'done');
  const done = (tasks.data ?? []).filter((task) => task.status === 'done');

  return (
    <div className="tasks">
      {!record.deleted_at && (
        <Can permission="records.write">
          <button
            type="button"
            className="button button--primary"
            onClick={() => openTaskDialog({ entity, record })}
          >
            {t('tasks.new')}
          </button>
        </Can>
      )}
      {tasks.isPending ? (
        <p>{t('common.loading')}</p>
      ) : (tasks.data ?? []).length === 0 ? (
        <p className="record-page__muted">{t('tasks.emptyRecord')}</p>
      ) : (
        <>
          <section aria-label={t('tasks.groups.todo')}>
            <h3 className="tasks__group">{t('tasks.groups.todo')}</h3>
            <ul className="tasks__list">
              {open.map((task) => (
                <TaskRow key={task.id} task={task} showLinks={false} />
              ))}
            </ul>
          </section>
          {done.length > 0 && (
            <section aria-label={t('tasks.groups.done')}>
              <h3 className="tasks__group">{t('tasks.groups.done')}</h3>
              <ul className="tasks__list">
                {done.map((task) => (
                  <TaskRow key={task.id} task={task} showLinks={false} />
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}
