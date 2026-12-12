import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  fetchFunnelSettings,
  type FunnelSettings,
  funnelSettingsKey,
  type FunnelStepValue,
  saveFunnelSettings,
} from '@/api/dashboard';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { STEP_LABELS } from '@/features/dashboard/FunnelChart';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { SettingsMeta, settingsErrorMessage } from '@/pages/settings/SettingsMeta';

import './work-settings.css';

const STEPS: FunnelStepValue[] = ['meeting', 'offer', 'won'];
const LABEL_MAX = 40;

/**
 * Inställningar → Översikt (#98): "Steg i tratten" per stage of every pipeline and
 * "Namn på sista steget" ("Kund", or "Sponsor"). Admins edit, everyone else reads.
 */
export function FunnelSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [justSaved, setJustSaved] = useState(false);
  const settings = useQuery({
    queryKey: funnelSettingsKey(organization.slug),
    queryFn: () => fetchFunnelSettings(organization.slug),
  });

  return (
    <>
      <PageHeader title={t('settings.sections.dashboard')} />
      {settings.isPending ? (
        <RouteSkeleton />
      ) : settings.isError ? (
        <p role="alert">
          {settings.error instanceof ApiError ? errorMessage(settings.error) : t('errors.generic')}
        </p>
      ) : (
        <>
          <FunnelForm
            key={settings.data.updated_at ?? 'defaults'}
            initial={settings.data}
            justSaved={justSaved}
            onSavedChange={setJustSaved}
          />
          <SettingsMeta
            settings={settings.data}
            renderHistory={(id) => <RecordTimeline entityType="dashboard_settings" entityId={id} />}
          />
        </>
      )}
    </>
  );
}

function FunnelForm({
  initial,
  justSaved,
  onSavedChange,
}: {
  initial: FunnelSettings;
  justSaved: boolean;
  onSavedChange: (saved: boolean) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const labelId = useId();
  const hintId = useId();
  const start = Object.fromEntries(
    initial.pipelines.flatMap((pipeline) =>
      pipeline.stages.map((stage) => [stage.id, stage.funnel_step]),
    ),
  ) as Record<string, FunnelStepValue | null>;
  const [steps, setSteps] = useState(start);
  const [label, setLabel] = useState(initial.last_step_label);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const readOnly = !initial.can_edit;
  const changed = Object.keys(steps).filter((id) => steps[id] !== start[id]);
  const trimmed = label.trim();
  const invalid = trimmed.length === 0 || trimmed.length > LABEL_MAX;
  const dirty = changed.length > 0 || trimmed !== initial.last_step_label;

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty || invalid) return;
    setSaving(true);
    setError(null);
    try {
      await saveFunnelSettings(organization.slug, {
        last_step_label: trimmed,
        stages: changed.map((id) => ({ stage_id: id, funnel_step: steps[id] ?? null })),
        expected_updated_at: initial.updated_at,
      });
      onSavedChange(true);
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'settings'] });
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'dashboard'] });
    } catch (caught) {
      setError(settingsErrorMessage(caught));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate>
      <fieldset className="settings-form" disabled={readOnly || saving}>
        {readOnly && <p className="settings-form__hint">{t('settings.readOnly')}</p>}
        <p className="settings-form__hint">{t('settings.funnel.intro')}</p>

        <div className="settings-form__field">
          <label htmlFor={labelId}>{t('settings.funnel.lastStepLabel')}</label>
          <input
            id={labelId}
            value={label}
            maxLength={LABEL_MAX}
            aria-invalid={invalid}
            aria-describedby={hintId}
            onChange={(event) => {
              setLabel(event.target.value);
              onSavedChange(false);
            }}
          />
          <span id={hintId} className="settings-form__hint">
            {t('settings.funnel.lastStepHint')}
          </span>
        </div>

        {initial.pipelines.map((pipeline) => (
          <fieldset key={pipeline.id} className="settings-form__field work-settings__group">
            <legend>{t('settings.funnel.stagesOf', { pipeline: pipeline.name })}</legend>
            {pipeline.stages.map((stage) => (
              <StageSelect
                key={stage.id}
                name={stage.name}
                value={steps[stage.id] ?? null}
                lastStepLabel={trimmed || initial.last_step_label}
                onChange={(value) => {
                  setSteps((current) => ({ ...current, [stage.id]: value }));
                  onSavedChange(false);
                }}
              />
            ))}
          </fieldset>
        ))}

        {!readOnly && (
          <div className="settings-form__actions">
            <button
              type="submit"
              className="button button--primary"
              disabled={!dirty || invalid || saving}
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

function StageSelect({
  name,
  value,
  lastStepLabel,
  onChange,
}: {
  name: string;
  value: FunnelStepValue | null;
  lastStepLabel: string;
  onChange: (value: FunnelStepValue | null) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div className="work-settings__funnel-step">
      <label htmlFor={id}>{name}</label>
      <select
        id={id}
        value={value ?? ''}
        onChange={(event) => onChange((event.target.value || null) as FunnelStepValue | null)}
      >
        <option value="">{t('settings.funnel.none')}</option>
        {STEPS.map((step) => (
          <option key={step} value={step}>
            {step === 'won' ? lastStepLabel : t(STEP_LABELS[step])}
          </option>
        ))}
      </select>
    </div>
  );
}
