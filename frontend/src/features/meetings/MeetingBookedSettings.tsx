import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { usePipelines } from '@/api/deals';
import { ApiError, api } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';

import '@/pages/settings/settings.css';

/** The `meeting_booked` settings section (#128). */
export interface MeetingBookedSettings {
  mode: 'off' | 'suggest' | 'auto';
  /** Null: each pipeline's own "Möte bokat" stage. */
  stage_id: string | null;
}

const PATH = '/settings/sections/meeting_booked';
const settingsKey = (slug: string) => ['org', slug, 'settings', 'meeting_booked'] as const;

/** "Bokade möten" on Inställningar → Pipelines, for admins. */
export function MeetingBookedSettingsForm() {
  const { organization } = useOrg();
  const slug = organization.slug;
  const settings = useQuery({
    queryKey: settingsKey(slug),
    queryFn: () => api<MeetingBookedSettings>(orgPath(slug, PATH)),
  });
  if (!settings.data) return null;
  return <Fields initial={settings.data} slug={slug} />;
}

function Fields({ initial, slug }: { initial: MeetingBookedSettings; slug: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const pipelines = usePipelines();
  const base = useId();
  const [mode, setMode] = useState(initial.mode);
  const [stageId, setStageId] = useState(initial.stage_id ?? '');
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const many = (pipelines.data?.length ?? 0) > 1;
  const openStages = (pipelines.data ?? []).flatMap((pipeline) =>
    pipeline.stages
      .filter((stage) => stage.category === 'open')
      .map((stage) => ({
        id: stage.id,
        label: many ? `${pipeline.name} · ${stage.name}` : stage.name,
      })),
  );

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setStatus(null);
    setError(null);
    try {
      const saved = await api<MeetingBookedSettings>(orgPath(slug, PATH), {
        method: 'PATCH',
        json: { mode, stage_id: stageId || null },
      });
      queryClient.setQueryData(settingsKey(slug), saved);
      setStatus(t('meetings.booked.saved'));
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    }
  }

  return (
    <form
      className="settings-form settings-form__section"
      onSubmit={(e) => void submit(e)}
      noValidate
    >
      <h2>{t('meetings.booked.title')}</h2>
      <p className="settings-form__hint">{t('meetings.booked.intro')}</p>
      <label className="settings-form__field" htmlFor={`${base}-mode`}>
        <span>{t('meetings.booked.mode')}</span>
        <select
          id={`${base}-mode`}
          value={mode}
          aria-describedby={`${base}-mode-hint`}
          onChange={(e) => setMode(e.target.value as MeetingBookedSettings['mode'])}
        >
          <option value="off">{t('meetings.booked.modeOff')}</option>
          <option value="suggest">{t('meetings.booked.modeSuggest')}</option>
          <option value="auto">{t('meetings.booked.modeAuto')}</option>
        </select>
      </label>
      <span id={`${base}-mode-hint`} className="settings-form__hint">
        {t('meetings.booked.modeAutoHint')}
      </span>
      <label className="settings-form__field" htmlFor={`${base}-stage`}>
        <span>{t('meetings.booked.stage')}</span>
        <select id={`${base}-stage`} value={stageId} onChange={(e) => setStageId(e.target.value)}>
          <option value="">{t('meetings.booked.stageDefault')}</option>
          {openStages.map((stage) => (
            <option key={stage.id} value={stage.id}>
              {stage.label}
            </option>
          ))}
        </select>
      </label>
      {error && (
        <span className="settings-form__error" role="alert">
          {error}
        </span>
      )}
      <div className="settings-form__actions">
        <button type="submit" className="button button--primary">
          {t('settings.save')}
        </button>
        {status && (
          <span className="settings-form__status" role="status">
            {status}
          </span>
        )}
      </div>
    </form>
  );
}
