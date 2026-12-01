import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { PipelineSettings } from '@/api/settingsKunder';
import { SettingsDialog } from '@/features/settings/SettingsDialog';

interface MoveDealsDialogProps {
  title: string;
  /** Live deals that must move first; 0 asks only for confirmation. */
  deals: number;
  /** The pipelines whose stages are possible targets (already filtered by the caller). */
  targets: PipelineSettings[];
  /** A stage that can never be the target (the one being removed). */
  excludeStageId?: string;
  confirmLabel: string;
  busy: boolean;
  onConfirm: (moveTo: string | null) => void;
  onCancel: () => void;
}

/**
 * "Ta bort steg" / "Ta bort pipeline": with deals, "{n} affärer ligger i detta steg. Flytta
 * dem till:" and a stage select; the deals move and the stage goes in one transaction.
 */
export function MoveDealsDialog({
  title,
  deals,
  targets,
  excludeStageId,
  confirmLabel,
  busy,
  onConfirm,
  onCancel,
}: MoveDealsDialogProps) {
  const { t } = useTranslation();
  const selectId = useId();
  const [target, setTarget] = useState('');
  const showPipeline = targets.length > 1;

  return (
    <SettingsDialog
      title={title}
      confirmLabel={confirmLabel}
      busy={busy}
      invalid={deals > 0 && !target}
      danger
      onConfirm={() => onConfirm(deals > 0 ? target : null)}
      onCancel={onCancel}
    >
      {deals > 0 ? (
        <div className="kunder-settings__dialog-field">
          <label htmlFor={selectId}>
            {t('kunderSettings.pipelines.moveDeals', { count: deals })}
          </label>
          <select id={selectId} value={target} onChange={(event) => setTarget(event.target.value)}>
            <option value="">{t('kunderSettings.pipelines.chooseStage')}</option>
            {targets.map((pipeline) =>
              pipeline.stages
                .filter((stage) => stage.id !== excludeStageId)
                .map((stage) => (
                  <option key={stage.id} value={stage.id}>
                    {showPipeline
                      ? t('kunderSettings.pipelines.stageInPipeline', {
                          stage: stage.name,
                          pipeline: pipeline.name,
                        })
                      : stage.name}
                  </option>
                )),
            )}
          </select>
        </div>
      ) : (
        <p>{t('kunderSettings.pipelines.noDeals')}</p>
      )}
    </SettingsDialog>
  );
}
