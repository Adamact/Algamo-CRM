import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RecomputePrompt } from '@/features/follow-ups/RecomputePrompt';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { usePipelines } from '@/api/deals';
import {
  fetchFollowUpPreview,
  fetchFollowUpSettings,
  type FollowUpRules,
  type FollowUpSettings,
  followUpSettingsKey,
  saveFollowUpSettings,
} from '@/api/workSettings';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { ApiError } from '@/lib/api';
import { formatShortDate } from '@/lib/dates';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';
import { SettingsMeta, settingsErrorMessage } from '@/pages/settings/SettingsMeta';

import './work-settings.css';

const RULE_KEYS = [
  'auto_follow_up_enabled',
  'first_wait_working_days',
  'next_wait_working_days',
  'max_attempts',
  'reply_scope',
  'auto_create_for',
  'default_owner',
] as const;

const LIMITS = {
  first_wait_working_days: [1, 30],
  next_wait_working_days: [1, 30],
  max_attempts: [1, 10],
} as const;
type NumberKey = keyof typeof LIMITS;

const NUMBER_LABELS = {
  first_wait_working_days: {
    before: 'settings.followUps.firstWaitBefore',
    after: 'settings.followUps.firstWaitAfter',
  },
  next_wait_working_days: {
    before: 'settings.followUps.nextWaitBefore',
    after: 'settings.followUps.nextWaitAfter',
  },
  max_attempts: { before: 'settings.followUps.maxAttempts', after: null },
} as const;

type Form = FollowUpRules & { stop_stage_ids: string[] };

/** Inställningar → Uppföljning (#86): admins edit, everyone else reads. */
export function FollowUpSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [justSaved, setJustSaved] = useState(false);
  const settings = useQuery({
    queryKey: followUpSettingsKey(organization.slug),
    queryFn: () => fetchFollowUpSettings(organization.slug),
  });

  return (
    <>
      <PageHeader title={t('settings.sections.followUps')} />
      {settings.isPending ? (
        <RouteSkeleton />
      ) : settings.isError ? (
        <p role="alert">
          {settings.error instanceof ApiError ? errorMessage(settings.error) : t('errors.generic')}
        </p>
      ) : (
        <>
          <FollowUpForm
            key={settings.data.updated_at ?? 'defaults'}
            initial={settings.data}
            justSaved={justSaved}
            onSavedChange={setJustSaved}
          />
          <RecomputePrompt saved={justSaved} />
          <SettingsMeta
            settings={settings.data}
            renderHistory={(id) => <RecordTimeline entityType="follow_up_settings" entityId={id} />}
          />
        </>
      )}
    </>
  );
}

function Preview() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const preview = useQuery({
    queryKey: ['org', organization.slug, 'settings', 'follow-ups', 'preview'],
    queryFn: () => fetchFollowUpPreview(organization.slug),
  });
  if (!preview.data) return null;
  return (
    <p className="work-settings__preview" role="status">
      {preview.data.auto_follow_up_enabled
        ? t('settings.followUps.preview', {
            sent: formatShortDate(preview.data.sent_on),
            due: formatShortDate(preview.data.due_on),
          })
        : t('settings.followUps.previewOff')}{' '}
      <Link to={orgPath(organization.slug, '/settings/working-days')}>
        {t('settings.sections.workingDays')}
      </Link>
    </p>
  );
}

function FollowUpForm({
  initial,
  justSaved,
  onSavedChange,
}: {
  initial: FollowUpSettings;
  justSaved: boolean;
  onSavedChange: (saved: boolean) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const pipelines = usePipelines();
  const ids = {
    first_wait_working_days: useId(),
    next_wait_working_days: useId(),
    max_attempts: useId(),
    autoCreate: useId(),
    owner: useId(),
  };
  const start: Form = {
    ...Object.fromEntries(RULE_KEYS.map((key) => [key, initial[key]])),
    stop_stage_ids: initial.stop_stage_ids,
  } as Form;
  const [form, setForm] = useState<Form>(start);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const readOnly = !initial.can_edit;

  const invalid = (Object.keys(LIMITS) as NumberKey[]).filter((key) => {
    const [min, max] = LIMITS[key];
    const value = form[key];
    return !Number.isInteger(value) || value < min || value > max;
  });
  const dirty =
    RULE_KEYS.some((key) => form[key] !== start[key]) ||
    [...form.stop_stage_ids].sort().join() !== [...start.stop_stage_ids].sort().join();

  function set<K extends keyof Form>(key: K, value: Form[K]) {
    setForm((current) => ({ ...current, [key]: value }));
    onSavedChange(false);
  }

  function toggleStage(id: string) {
    set(
      'stop_stage_ids',
      form.stop_stage_ids.includes(id)
        ? form.stop_stage_ids.filter((s) => s !== id)
        : [...form.stop_stage_ids, id],
    );
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty || invalid.length > 0) return;
    setSaving(true);
    setError(null);
    try {
      await saveFollowUpSettings(organization.slug, {
        ...form,
        expected_updated_at: initial.updated_at,
      });
      onSavedChange(true);
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'settings'] });
    } catch (caught) {
      setError(settingsErrorMessage(caught));
    } finally {
      setSaving(false);
    }
  }

  const openStages = (pipelines.data ?? [])
    .map((pipeline) => ({
      ...pipeline,
      stages: pipeline.stages.filter((stage) => stage.category === 'open'),
    }))
    .filter((pipeline) => pipeline.stages.length > 0);

  return (
    <form onSubmit={onSubmit} noValidate>
      <fieldset className="settings-form" disabled={readOnly || saving}>
        {readOnly && <p className="settings-form__hint">{t('settings.readOnly')}</p>}
        <Preview />

        <div className="settings-form__field">
          <label className="work-settings__check">
            <input
              type="checkbox"
              checked={form.auto_follow_up_enabled}
              onChange={(event) => set('auto_follow_up_enabled', event.target.checked)}
            />
            {t('settings.followUps.auto')}
          </label>
          <span className="settings-form__hint">{t('settings.followUps.autoHint')}</span>
        </div>

        {(Object.keys(LIMITS) as NumberKey[]).map((key) => {
          const [min, max] = LIMITS[key];
          const labels = NUMBER_LABELS[key];
          return (
            <div key={key} className="settings-form__field">
              <span className="work-settings__number">
                <label htmlFor={ids[key]}>{t(labels.before)}</label>
                <input
                  id={ids[key]}
                  type="number"
                  min={min}
                  max={max}
                  step={1}
                  value={Number.isNaN(form[key]) ? '' : form[key]}
                  aria-invalid={invalid.includes(key)}
                  onChange={(event) => set(key, event.target.valueAsNumber)}
                />
                {labels.after && <span>{t(labels.after)}</span>}
              </span>
              {key === 'max_attempts' && (
                <span className="settings-form__hint">
                  {t('settings.followUps.maxAttemptsHint')}
                </span>
              )}
              {invalid.includes(key) && (
                <span className="settings-form__error" role="alert">
                  {t('settings.followUps.between', { min, max })}
                </span>
              )}
            </div>
          );
        })}

        <div className="settings-form__field">
          <label className="work-settings__check">
            <input
              type="checkbox"
              checked={form.reply_scope === 'company'}
              onChange={(event) => set('reply_scope', event.target.checked ? 'company' : 'person')}
            />
            {t('settings.followUps.replyScope')}
          </label>
          <span className="settings-form__hint">{t('settings.followUps.replyScopeHint')}</span>
        </div>

        <fieldset className="settings-form__field work-settings__group">
          <legend>{t('settings.followUps.stopStages')}</legend>
          <span className="settings-form__hint">{t('settings.followUps.stopStagesHint')}</span>
          {openStages.map((pipeline) => (
            <div key={pipeline.id} className="work-settings__stages">
              <strong>{pipeline.name}</strong>
              {pipeline.stages.map((stage) => (
                <label key={stage.id} className="work-settings__check">
                  <input
                    type="checkbox"
                    checked={form.stop_stage_ids.includes(stage.id)}
                    onChange={() => toggleStage(stage.id)}
                  />
                  {stage.name}
                </label>
              ))}
            </div>
          ))}
        </fieldset>

        <label className="settings-form__field" htmlFor={ids.autoCreate}>
          <span>{t('settings.followUps.autoCreateFor')}</span>
          <select
            id={ids.autoCreate}
            value={form.auto_create_for}
            onChange={(event) =>
              set('auto_create_for', event.target.value as Form['auto_create_for'])
            }
          >
            <option value="crm_outreach">{t('settings.followUps.autoCreateCrm')}</option>
            <option value="all_sent_to_contacts">{t('settings.followUps.autoCreateAll')}</option>
          </select>
        </label>

        <label className="settings-form__field" htmlFor={ids.owner}>
          <span>{t('settings.followUps.defaultOwner')}</span>
          <select
            id={ids.owner}
            value={form.default_owner}
            onChange={(event) => set('default_owner', event.target.value as Form['default_owner'])}
          >
            <option value="sender">{t('settings.followUps.ownerSender')}</option>
            <option value="record_owner">{t('settings.followUps.ownerRecord')}</option>
          </select>
        </label>

        {!readOnly && (
          <div className="settings-form__actions">
            <button
              type="submit"
              className="button button--primary"
              disabled={!dirty || invalid.length > 0 || saving}
            >
              {t('settings.save')}
            </button>
            {justSaved && !dirty && (
              <span className="settings-form__status" role="status">
                {t('settings.saved')}
              </span>
            )}
            {error && (
              <span className="settings-form__error" role="alert">
                {error}
              </span>
            )}
          </div>
        )}
      </fieldset>
    </form>
  );
}
