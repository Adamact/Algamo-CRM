import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { Pipeline, Stage } from '@/api/deals';
import type { FieldOption } from '@/api/meta';
import { DEFAULT_EXEMPT_COMPANY_STATUSES } from '@/api/privacy';

import './retentionExemptions.css';

/** The stages the scan exempts by default (a won deal), as a starting point for a choice. */
export function defaultExemptStageIds(pipelines: Pipeline[]): string[] {
  return pipelines.flatMap((p) => p.stages.filter((s) => s.category === 'won').map((s) => s.id));
}

export function defaultExemptStatuses(options: FieldOption[]): string[] {
  return options
    .map((o) => o.value)
    .filter((value) => DEFAULT_EXEMPT_COMPANY_STATUSES.includes(value));
}

interface Props {
  /** null: "Standard", the scan's defaults. */
  stageIds: string[] | null;
  onStageIds: (ids: string[] | null) => void;
  statuses: string[] | null;
  onStatuses: (values: string[] | null) => void;
  pipelines: Pipeline[] | undefined;
  statusOptions: FieldOption[] | undefined;
  failed: boolean;
}

/**
 * Inställningar → Integritet → "Undantag från gallring" (#383): the deal stages and company
 * statuses whose contacts the retention scan (#117) never flags. "Standard" keeps the
 * scan's defaults, which follow later pipeline changes; "Välj själv" stores a list.
 */
export function RetentionExemptions({
  stageIds,
  onStageIds,
  statuses,
  onStatuses,
  pipelines,
  statusOptions,
  failed,
}: Props) {
  const { t } = useTranslation();
  const ids = useId();

  function stageExempt(stage: Stage): boolean {
    if (stage.category === 'open') return true;
    return stageIds === null ? stage.category === 'won' : stageIds.includes(stage.id);
  }

  function statusExempt(value: string): boolean {
    return statuses === null
      ? DEFAULT_EXEMPT_COMPANY_STATUSES.includes(value)
      : statuses.includes(value);
  }

  function toggle(list: string[], value: string, on: boolean): string[] {
    return on ? [...list.filter((v) => v !== value), value] : list.filter((v) => v !== value);
  }

  return (
    <fieldset className="settings-form__field" aria-describedby={`${ids}-hint`}>
      <legend>{t('privacy.settings.exemptions.legend')}</legend>
      <span id={`${ids}-hint`} className="settings-form__hint">
        {t('privacy.settings.exemptions.hint')}
      </span>
      {failed && <p role="alert">{t('errors.generic')}</p>}
      <fieldset>
        <legend>{t('privacy.settings.exemptions.stages')}</legend>
        <Mode
          name={`${ids}-stages`}
          custom={stageIds !== null}
          standardLabel={t('privacy.settings.exemptions.stagesStandard')}
          disabled={!pipelines}
          onChange={(custom) => onStageIds(custom ? defaultExemptStageIds(pipelines ?? []) : null)}
        />
        {!pipelines && !failed && <p>{t('common.loading')}</p>}
        {pipelines?.map((pipeline) => (
          <div
            key={pipeline.id}
            role="group"
            aria-labelledby={`${ids}-pipeline-${pipeline.id}`}
            className="retention-exemptions__group"
          >
            <span id={`${ids}-pipeline-${pipeline.id}`} className="retention-exemptions__name">
              {pipeline.name}
            </span>
            {pipeline.stages.map((stage) => (
              <label key={stage.id} className="settings-form__checkbox">
                <input
                  type="checkbox"
                  checked={stageExempt(stage)}
                  disabled={stage.category === 'open' || stageIds === null}
                  onChange={(event) =>
                    onStageIds(toggle(stageIds ?? [], stage.id, event.target.checked))
                  }
                />
                {stage.name}
              </label>
            ))}
          </div>
        ))}
        <span className="settings-form__hint">{t('privacy.settings.exemptions.openStages')}</span>
      </fieldset>
      <fieldset>
        <legend>{t('privacy.settings.exemptions.statuses')}</legend>
        <Mode
          name={`${ids}-statuses`}
          custom={statuses !== null}
          standardLabel={t('privacy.settings.exemptions.statusesStandard')}
          disabled={!statusOptions}
          onChange={(custom) =>
            onStatuses(custom ? defaultExemptStatuses(statusOptions ?? []) : null)
          }
        />
        {!statusOptions && !failed && <p>{t('common.loading')}</p>}
        {statusOptions?.map((option) => (
          <label key={option.value} className="settings-form__checkbox">
            <input
              type="checkbox"
              checked={statusExempt(option.value)}
              disabled={statuses === null}
              onChange={(event) =>
                onStatuses(toggle(statuses ?? [], option.value, event.target.checked))
              }
            />
            {option.label ?? (option.label_key ? t(option.label_key as never) : option.value)}
          </label>
        ))}
      </fieldset>
    </fieldset>
  );
}

function Mode({
  name,
  custom,
  standardLabel,
  disabled,
  onChange,
}: {
  name: string;
  custom: boolean;
  standardLabel: string;
  disabled: boolean;
  onChange: (custom: boolean) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="retention-exemptions__mode">
      <label className="settings-form__checkbox">
        <input
          type="radio"
          name={name}
          checked={!custom}
          disabled={disabled}
          onChange={() => onChange(false)}
        />
        {standardLabel}
      </label>
      <label className="settings-form__checkbox">
        <input
          type="radio"
          name={name}
          checked={custom}
          disabled={disabled}
          onChange={() => onChange(true)}
        />
        {t('privacy.settings.exemptions.custom')}
      </label>
    </div>
  );
}
