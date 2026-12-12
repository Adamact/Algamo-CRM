import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { usePipelines } from '@/api/deals';
import {
  archiveGoal,
  createGoal,
  type Goal,
  type GoalInput,
  goalsKey,
  goalWidgetsKey,
  restoreGoal,
  updateGoal,
  useGoals,
} from '@/api/goals';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { formatWholeMoney } from '@/features/dashboard/format';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { amountInput, parseSwedishAmount } from '@/lib/money';
import { useOrg } from '@/org/useOrg';

import '@/features/dashboard/dashboard.css';

const NAME_MAX = 100;

/**
 * Inställningar → Mål (#99): every member sees the goals; owners and admins create, edit,
 * archive ("Arkivera") and restore them. Each goal with "Visa på översikten" is a widget
 * on Översikt.
 */
export function GoalsSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const [showArchived, setShowArchived] = useState(false);
  const goals = useGoals(showArchived);
  const pipelines = usePipelines();
  const [editing, setEditing] = useState<string | 'new' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canEdit = goals.data?.can_edit ?? false;
  const pipelineName = (id: string | null) =>
    id === null
      ? t('dashboard.goals.allPipelines')
      : (pipelines.data?.find((p) => p.id === id)?.name ?? '');

  async function run(action: () => Promise<unknown>): Promise<string | null> {
    setError(null);
    try {
      await action();
      await queryClient.invalidateQueries({ queryKey: goalsKey(slug) });
      await queryClient.invalidateQueries({ queryKey: goalWidgetsKey(slug) });
      return null;
    } catch (caught) {
      return goalError(caught, t);
    }
  }

  const list = goals.data?.goals ?? [];

  return (
    <>
      <PageHeader title={t('settings.sections.goals')} />
      <p className="settings-form__hint">{t('goals.intro')}</p>
      {goals.data && !canEdit && <p className="settings-form__hint">{t('settings.readOnly')}</p>}
      <label className="settings-form__checkbox">
        <input
          type="checkbox"
          checked={showArchived}
          onChange={(event) => setShowArchived(event.target.checked)}
        />
        {t('goals.showArchived')}
      </label>
      {goals.isPending ? (
        <RouteSkeleton />
      ) : list.length === 0 ? (
        <p className="settings-form__hint">{t('goals.empty')}</p>
      ) : (
        <ul className="goal-settings__list">
          {list.map((goal) =>
            editing === goal.id ? (
              <li key={goal.id}>
                <GoalForm
                  initial={goal}
                  onCancel={() => setEditing(null)}
                  onSave={async (body) => {
                    const failure = await run(() =>
                      updateGoal(slug, goal.id, { ...body, expected_updated_at: goal.updated_at }),
                    );
                    if (failure === null) setEditing(null);
                    return failure;
                  }}
                />
              </li>
            ) : (
              <li key={goal.id} className="goal-settings__item">
                <div>
                  <strong>
                    {goal.archived_at ? t('goals.archivedName', { name: goal.name }) : goal.name}
                  </strong>
                  <p className="record-page__muted">
                    {t('goals.summary', {
                      target: formatWholeMoney(goal.target_amount_minor, goal.currency),
                      from: formatDate(goal.period_start),
                      to: formatDate(goal.period_end),
                      pipeline: pipelineName(goal.pipeline_id),
                    })}
                  </p>
                  <p className="record-page__muted">
                    {[
                      goal.include_in_kind ? t('goals.inKindIncluded') : t('goals.moneyOnly'),
                      goal.show_on_dashboard ? t('goals.onDashboard') : t('goals.notOnDashboard'),
                    ].join(' · ')}
                  </p>
                </div>
                {canEdit && (
                  <span className="goal-settings__actions">
                    {goal.archived_at ? (
                      <button
                        type="button"
                        className="button"
                        onClick={() => void run(() => restoreGoal(slug, goal.id)).then(setError)}
                      >
                        {t('goals.restore', { name: goal.name })}
                      </button>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="button"
                          onClick={() => setEditing(goal.id)}
                        >
                          {t('goals.edit', { name: goal.name })}
                        </button>
                        <button
                          type="button"
                          className="button"
                          onClick={() => void run(() => archiveGoal(slug, goal.id)).then(setError)}
                        >
                          {t('goals.archive', { name: goal.name })}
                        </button>
                      </>
                    )}
                  </span>
                )}
              </li>
            ),
          )}
        </ul>
      )}
      {error && (
        <p className="settings-form__error" role="alert">
          {error}
        </p>
      )}
      {canEdit &&
        (editing === 'new' ? (
          <GoalForm
            onCancel={() => setEditing(null)}
            onSave={async (body) => {
              const failure = await run(() => createGoal(slug, body));
              if (failure === null) setEditing(null);
              return failure;
            }}
          />
        ) : (
          <button
            type="button"
            className="button button--primary"
            onClick={() => setEditing('new')}
          >
            {t('goals.new')}
          </button>
        ))}
    </>
  );
}

const FIELD_ERRORS = {
  'name:required': 'goals.errors.nameRequired',
  'name:length': 'goals.errors.nameLength',
  'period_start:required': 'goals.errors.datesRequired',
  'period_end:required': 'goals.errors.datesRequired',
  'period_end:before_start': 'goals.errors.endBeforeStart',
  'target_amount_minor:required': 'goals.errors.target',
  'target_amount_minor:range': 'goals.errors.target',
  'pipeline_id:not_found': 'goals.errors.pipeline',
} as const;

function goalError(
  caught: unknown,
  t: (key: GoalErrorKey | 'goals.errors.stale' | 'errors.generic') => string,
): string {
  if (!(caught instanceof ApiError)) return t('errors.generic');
  if (caught.code === 'stale_write') return t('goals.errors.stale');
  if (caught.code === 'invalid_field') {
    const details = caught.details as { field?: string; reason?: string };
    const key = `${details.field}:${details.reason}`;
    if (Object.hasOwn(FIELD_ERRORS, key)) return t(FIELD_ERRORS[key as keyof typeof FIELD_ERRORS]);
  }
  return errorMessage(caught);
}

/** The checks the server makes too, so most mistakes never leave the form. */
export function validateGoal(input: {
  name: string;
  from: string;
  to: string;
  target: string;
}): { error: GoalErrorKey } | { target: number } {
  if (!input.name.trim()) return { error: 'goals.errors.nameRequired' };
  if (input.name.trim().length > NAME_MAX) return { error: 'goals.errors.nameLength' };
  if (!input.from || !input.to) return { error: 'goals.errors.datesRequired' };
  if (input.to < input.from) return { error: 'goals.errors.endBeforeStart' };
  const target = parseSwedishAmount(input.target);
  if (target === null || target <= 0) return { error: 'goals.errors.target' };
  return { target };
}

type GoalErrorKey = (typeof FIELD_ERRORS)[keyof typeof FIELD_ERRORS];

type GoalField = 'name' | 'from' | 'to' | 'target';

/** The input a form error is about: it is marked invalid, described by the message and focused. */
const ERROR_FIELD: Partial<Record<GoalErrorKey, GoalField>> = {
  'goals.errors.nameRequired': 'name',
  'goals.errors.nameLength': 'name',
  'goals.errors.datesRequired': 'from',
  'goals.errors.endBeforeStart': 'to',
  'goals.errors.target': 'target',
};

function GoalForm({
  initial,
  onSave,
  onCancel,
}: {
  initial?: Goal;
  onSave: (body: GoalInput) => Promise<string | null>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const pipelines = usePipelines();
  const ids = {
    name: useId(),
    pipeline: useId(),
    from: useId(),
    to: useId(),
    target: useId(),
    error: useId(),
  };
  const [name, setName] = useState(initial?.name ?? '');
  const [pipelineId, setPipelineId] = useState(initial?.pipeline_id ?? '');
  const [from, setFrom] = useState(initial?.period_start ?? '');
  const [to, setTo] = useState(initial?.period_end ?? '');
  const [target, setTarget] = useState(amountInput(initial?.target_amount_minor ?? null));
  const [inKind, setInKind] = useState(initial?.include_in_kind ?? true);
  const [onDashboard, setOnDashboard] = useState(initial?.show_on_dashboard ?? true);
  const [error, setError] = useState<string | null>(null);
  const [errorField, setErrorField] = useState<GoalField | null>(null);
  const [saving, setSaving] = useState(false);

  /** `aria-invalid` and the message for the input the error is about. */
  function invalid(field: GoalField) {
    return errorField === field && error
      ? { 'aria-invalid': true as const, 'aria-describedby': ids.error }
      : {};
  }

  const marks = {
    name: invalid('name'),
    from: invalid('from'),
    to: invalid('to'),
    target: invalid('target'),
  };

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const checked = validateGoal({ name, from, to, target });
    if ('error' in checked) {
      const field = ERROR_FIELD[checked.error] ?? null;
      setError(t(checked.error));
      setErrorField(field);
      if (field) document.getElementById(ids[field])?.focus();
      return;
    }
    setError(null);
    setErrorField(null);
    setSaving(true);
    const failure = await onSave({
      name: name.trim(),
      pipeline_id: pipelineId || null,
      period_start: from,
      period_end: to,
      target_amount_minor: checked.target,
      include_in_kind: inKind,
      show_on_dashboard: onDashboard,
    });
    setSaving(false);
    if (failure !== null) setError(failure);
  }

  return (
    <form
      className="settings-form goal-settings__form"
      aria-label={initial ? t('goals.editTitle', { name: initial.name }) : t('goals.new')}
      onSubmit={submit}
      noValidate
    >
      <label className="settings-form__field" htmlFor={ids.name}>
        <span>{t('fields.org_goal.name.label')}</span>
        <input
          id={ids.name}
          type="text"
          maxLength={NAME_MAX}
          placeholder={t('goals.namePlaceholder')}
          {...marks.name}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label className="settings-form__field" htmlFor={ids.pipeline}>
        <span>{t('fields.org_goal.pipeline.label')}</span>
        <select
          id={ids.pipeline}
          value={pipelineId}
          onChange={(e) => setPipelineId(e.target.value)}
        >
          <option value="">{t('dashboard.goals.allPipelines')}</option>
          {(pipelines.data ?? []).map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      <label className="settings-form__field" htmlFor={ids.from}>
        <span>{t('fields.org_goal.period_start.label')}</span>
        <input
          id={ids.from}
          type="date"
          {...marks.from}
          value={from}
          onChange={(e) => setFrom(e.target.value)}
        />
      </label>
      <label className="settings-form__field" htmlFor={ids.to}>
        <span>{t('fields.org_goal.period_end.label')}</span>
        <input
          id={ids.to}
          type="date"
          {...marks.to}
          value={to}
          onChange={(e) => setTo(e.target.value)}
        />
      </label>
      <label className="settings-form__field" htmlFor={ids.target}>
        <span>{t('fields.org_goal.target_amount.label')}</span>
        <input
          id={ids.target}
          type="text"
          inputMode="decimal"
          {...marks.target}
          value={target}
          onChange={(e) => setTarget(e.target.value)}
        />
      </label>
      <label className="settings-form__checkbox">
        <input type="checkbox" checked={inKind} onChange={(e) => setInKind(e.target.checked)} />
        {t('fields.org_goal.include_in_kind.label')}
      </label>
      <label className="settings-form__checkbox">
        <input
          type="checkbox"
          checked={onDashboard}
          onChange={(e) => setOnDashboard(e.target.checked)}
        />
        {t('fields.org_goal.show_on_dashboard.label')}
      </label>
      {error && (
        <span id={ids.error} className="settings-form__error" role="alert">
          {error}
        </span>
      )}
      <div className="settings-form__actions">
        <button type="submit" className="button button--primary" disabled={saving}>
          {t('settings.save')}
        </button>
        <button type="button" className="button" onClick={onCancel}>
          {t('companies.cancel')}
        </button>
      </div>
    </form>
  );
}
