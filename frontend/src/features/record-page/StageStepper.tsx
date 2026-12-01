import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { moveDeal, usePipelines } from '@/api/deals';
import { useRefreshRecord } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';
import { useToast } from '@/components/toast/Toast';
import { LostReasonDialog } from '@/features/deals/LostReasonDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

/** The step's classes: its category, and whether it is the deal's stage now. */
function stepClass(category: string, current: boolean): string {
  const base = `stage-stepper__step stage-stepper__step--${category}`;
  return current ? `${base} stage-stepper__step--current` : base;
}

interface StageStepperProps {
  deal: RecordRow;
  /** Läsare and deleted deals: the stages without buttons. */
  readOnly: boolean;
}

/**
 * The deal's stages (#39): its pipeline's open stages, then won and lost. A click moves
 * the deal (`POST …/move`); a lost stage first asks why.
 */
export function StageStepper({ deal, readOnly }: StageStepperProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const pipelines = usePipelines();
  const refresh = useRefreshRecord('deal');
  const toast = useToast();
  const [lostStage, setLostStage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pipeline = pipelines.data?.find((p) => p.id === deal.pipeline_id);
  if (!pipeline) return null;
  const stages = [
    ...pipeline.stages.filter((s) => s.category === 'open'),
    ...pipeline.stages.filter((s) => s.category === 'won'),
    ...pipeline.stages.filter((s) => s.category === 'lost'),
  ];

  async function move(stageId: string, lostReason?: string | null) {
    setBusy(true);
    try {
      await moveDeal(
        organization.slug,
        { id: deal.id, updated_at: String(deal.updated_at) },
        stageId,
        lostReason === undefined ? {} : { lost_reason: lostReason },
      );
    } catch (error) {
      toast({
        message: t('recordPage.saveFailed', {
          error: error instanceof ApiError ? errorMessage(error) : t('errors.generic'),
        }),
      });
    } finally {
      await refresh(deal.id);
      setBusy(false);
    }
  }

  return (
    <nav className="stage-stepper" aria-label={t('recordPage.stages')}>
      <ol>
        {stages.map((stage) => {
          const current = stage.id === deal.stage_id;
          const className = stepClass(stage.category, current);
          return (
            <li key={stage.id}>
              {readOnly || current ? (
                <span className={className} aria-current={current ? 'step' : undefined}>
                  {stage.name}
                </span>
              ) : (
                <button
                  type="button"
                  className={className}
                  disabled={busy}
                  aria-label={t('recordPage.moveTo', { stage: stage.name })}
                  onClick={() =>
                    stage.category === 'lost' ? setLostStage(stage.id) : void move(stage.id)
                  }
                >
                  {stage.name}
                </button>
              )}
            </li>
          );
        })}
      </ol>
      {lostStage && (
        <LostReasonDialog
          onCancel={() => setLostStage(null)}
          onSave={(reason) => {
            const stage = lostStage;
            setLostStage(null);
            void move(stage, reason);
          }}
        />
      )}
    </nav>
  );
}
