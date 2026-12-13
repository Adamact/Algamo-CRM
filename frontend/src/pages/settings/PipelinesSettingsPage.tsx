import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type PipelineSettings,
  settingsApi,
  type StageSettings,
  useDealCounts,
  usePipelineSettings,
  useRefreshKunderSettings,
} from '@/api/settingsKunder';
import { PageHeader } from '@/components/shell/PageHeader';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { MeetingBookedSettingsForm } from '@/features/meetings/MeetingBookedSettings';
import { MoveDealsDialog } from '@/features/settings/pipelines/MoveDealsDialog';
import { KIND_LABELS, NewPipelineDialog } from '@/features/settings/pipelines/NewPipelineDialog';
import { StageList } from '@/features/settings/pipelines/StageList';
import { useSettingsAction } from '@/features/settings/shared';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

type Removing =
  | { kind: 'stage'; pipeline: PipelineSettings; stage: StageSettings }
  | { kind: 'pipeline'; pipeline: PipelineSettings };

/**
 * Inställningar → Pipelines (#46): the organization's pipelines and their stages. Every
 * member sees them; only admins (`org.settings.update`) get edit controls.
 */
export function PipelinesSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canEdit = usePermission('org.settings.update');
  const pipelines = usePipelineSettings();
  const counts = useDealCounts();
  const refresh = useRefreshKunderSettings();
  const { busy, run } = useSettingsAction(refresh);
  const [creating, setCreating] = useState(false);
  const [removing, setRemoving] = useState<Removing | null>(null);
  const [history, setHistory] = useState<string | null>(null);
  const slug = organization.slug;
  const all = pipelines.data ?? [];
  const dealCounts = counts.data ?? {};

  function dealsIn(stages: StageSettings[]): number {
    return stages.reduce((sum, stage) => sum + (dealCounts[stage.id] ?? 0), 0);
  }

  return (
    <>
      <PageHeader
        title={t('kunderSettings.pipelines.title')}
        actions={
          canEdit && (
            <button
              type="button"
              className="button button--primary"
              onClick={() => setCreating(true)}
            >
              {t('kunderSettings.pipelines.new')}
            </button>
          )
        }
      />
      <div className="kunder-settings">
        {pipelines.isPending && <p>{t('common.loading')}</p>}
        {pipelines.isError && <p role="alert">{t('errors.generic')}</p>}
        {all.map((pipeline) => (
          <section key={pipeline.id} className="kunder-settings__card" aria-label={pipeline.name}>
            <div className="kunder-settings__card-head">
              {canEdit ? (
                <PipelineName
                  key={pipeline.updated_at}
                  pipeline={pipeline}
                  busy={busy}
                  onRename={(name) =>
                    void run(() => settingsApi.updatePipeline(slug, pipeline, { name }))
                  }
                />
              ) : (
                <h2>{pipeline.name}</h2>
              )}
              <span className="kunder-settings__muted">{t(KIND_LABELS[pipeline.kind])}</span>
              {pipeline.is_default ? (
                <span className="kunder-settings__badge">
                  {t('kunderSettings.pipelines.isDefault')}
                </span>
              ) : (
                canEdit && (
                  <button
                    type="button"
                    className="button button--small"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => settingsApi.updatePipeline(slug, pipeline, { is_default: true }),
                        t('kunderSettings.pipelines.defaultSet', { name: pipeline.name }),
                      )
                    }
                  >
                    {t('kunderSettings.pipelines.makeDefault')}
                  </button>
                )
              )}
              <span className="kunder-settings__actions kunder-settings__actions--end">
                <button
                  type="button"
                  className="button button--small"
                  aria-expanded={history === pipeline.id}
                  onClick={() => setHistory(history === pipeline.id ? null : pipeline.id)}
                >
                  {t('kunderSettings.showHistory')}
                </button>
                {canEdit && all.length > 1 && (
                  <button
                    type="button"
                    className="button button--small"
                    disabled={busy}
                    onClick={() => setRemoving({ kind: 'pipeline', pipeline })}
                  >
                    {t('kunderSettings.pipelines.delete')}
                  </button>
                )}
              </span>
            </div>
            <StageList
              pipeline={pipeline}
              counts={dealCounts}
              canEdit={canEdit}
              busy={busy}
              onUpdate={(stage, changes) =>
                void run(() => settingsApi.updateStage(slug, stage, pipeline.id, changes))
              }
              onDelete={(stage) => setRemoving({ kind: 'stage', pipeline, stage })}
              onReorder={(ids) => void run(() => settingsApi.reorderStages(slug, pipeline.id, ids))}
              onCreate={(name, category) =>
                void run(() => settingsApi.createStage(slug, pipeline.id, { name, category }))
              }
            />
            {history === pipeline.id && (
              <RecordTimeline entityType="pipeline" entityId={pipeline.id} />
            )}
          </section>
        ))}
      </div>

      {creating && (
        <NewPipelineDialog
          busy={busy}
          onCancel={() => setCreating(false)}
          onCreate={(values) => {
            setCreating(false);
            void run(
              () => settingsApi.createPipeline(slug, values),
              t('kunderSettings.pipelines.created', { name: values.name }),
            );
          }}
        />
      )}

      {removing?.kind === 'stage' && (
        <MoveDealsDialog
          title={t('kunderSettings.pipelines.deleteStageTitle', { name: removing.stage.name })}
          deals={dealCounts[removing.stage.id] ?? 0}
          targets={[removing.pipeline]}
          excludeStageId={removing.stage.id}
          confirmLabel={t('kunderSettings.pipelines.deleteStage')}
          busy={busy}
          onCancel={() => setRemoving(null)}
          onConfirm={(moveTo) => {
            const { pipeline, stage } = removing;
            setRemoving(null);
            void run(
              () => settingsApi.deleteStage(slug, pipeline.id, stage.id, moveTo),
              t('kunderSettings.pipelines.stageDeleted', { name: stage.name }),
            );
          }}
        />
      )}

      {canEdit && <MeetingBookedSettingsForm />}
      {removing?.kind === 'pipeline' && (
        <MoveDealsDialog
          title={t('kunderSettings.pipelines.deleteTitle', { name: removing.pipeline.name })}
          deals={dealsIn(removing.pipeline.stages)}
          targets={all.filter(
            (p) => p.id !== removing.pipeline.id && p.kind === removing.pipeline.kind,
          )}
          confirmLabel={t('kunderSettings.pipelines.delete')}
          busy={busy}
          onCancel={() => setRemoving(null)}
          onConfirm={(moveTo) => {
            const { pipeline } = removing;
            setRemoving(null);
            void run(
              () => settingsApi.deletePipeline(slug, pipeline.id, moveTo),
              t('kunderSettings.pipelines.deleted', { name: pipeline.name }),
            );
          }}
        />
      )}
    </>
  );
}

function PipelineName({
  pipeline,
  busy,
  onRename,
}: {
  pipeline: PipelineSettings;
  busy: boolean;
  onRename: (name: string) => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(pipeline.name);
  return (
    <input
      className="kunder-settings__name-input"
      aria-label={t('kunderSettings.pipelines.rename', { name: pipeline.name })}
      value={name}
      maxLength={100}
      disabled={busy}
      onChange={(event) => setName(event.target.value)}
      onBlur={() => {
        const next = name.trim();
        if (next && next !== pipeline.name) onRename(next);
        else setName(pipeline.name);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur();
      }}
    />
  );
}
