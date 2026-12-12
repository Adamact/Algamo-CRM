import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { PipelineSettings, StageCategory, StageSettings } from '@/api/settingsKunder';
import { ColorSelect, MoveButtons, moveItem, useRowDrag } from '@/features/settings/shared';
import { TableScroll } from '@/components/table/TableScroll';

export const CATEGORY_LABELS = {
  open: 'kunderSettings.pipelines.categories.open',
  won: 'kunderSettings.pipelines.categories.won',
  lost: 'kunderSettings.pipelines.categories.lost',
} as const;

type StageChanges = Partial<Pick<StageSettings, 'name' | 'category' | 'probability' | 'color'>>;

interface StageListProps {
  pipeline: PipelineSettings;
  counts: Record<string, number>;
  canEdit: boolean;
  busy: boolean;
  onUpdate: (stage: StageSettings, changes: StageChanges) => void;
  onDelete: (stage: StageSettings) => void;
  onReorder: (stageIds: string[]) => void;
  onCreate: (name: string, category: StageCategory) => void;
}

/** A pipeline's stages: inline Namn, Kategori, Sannolikhet and Färg, reorder, remove. */
export function StageList({
  pipeline,
  counts,
  canEdit,
  busy,
  onUpdate,
  onDelete,
  onReorder,
  onCreate,
}: StageListProps) {
  const { t } = useTranslation();
  const [newName, setNewName] = useState('');
  const [newCategory, setNewCategory] = useState<StageCategory>('open');
  const stages = pipeline.stages;

  function move(from: number, to: number) {
    onReorder(moveItem(stages, from, to).map((stage) => stage.id));
  }
  const dragProps = useRowDrag(move);

  return (
    <>
      <TableScroll label={t('kunderSettings.pipelines.stagesOf', { pipeline: pipeline.name })}>
        <table className="kunder-settings__table">
          <thead>
            <tr>
              <th scope="col">{t('kunderSettings.pipelines.columns.name')}</th>
              <th scope="col">{t('kunderSettings.pipelines.columns.category')}</th>
              <th scope="col">{t('kunderSettings.pipelines.columns.probability')}</th>
              <th scope="col">{t('kunderSettings.pipelines.columns.color')}</th>
              <th scope="col">{t('kunderSettings.pipelines.columns.deals')}</th>
              <th scope="col">
                <span className="visually-hidden">{t('kunderSettings.columns.actions')}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {stages.map((stage, index) => (
              <tr key={stage.id} {...(canEdit && !busy ? dragProps(index) : {})}>
                <StageRow
                  key={stage.updated_at}
                  stage={stage}
                  deals={counts[stage.id] ?? 0}
                  canEdit={canEdit}
                  busy={busy}
                  onUpdate={(changes) => onUpdate(stage, changes)}
                />
                <td>
                  {canEdit && (
                    <span className="kunder-settings__actions">
                      <MoveButtons
                        index={index}
                        count={stages.length}
                        name={stage.name}
                        disabled={busy}
                        onMove={move}
                      />
                      <button
                        type="button"
                        className="button button--small"
                        disabled={busy}
                        aria-label={t('kunderSettings.pipelines.deleteStageNamed', {
                          name: stage.name,
                        })}
                        onClick={() => onDelete(stage)}
                      >
                        {t('kunderSettings.pipelines.deleteStage')}
                      </button>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
      {canEdit && (
        <form
          className="kunder-settings__inline-form"
          onSubmit={(event) => {
            event.preventDefault();
            if (!newName.trim()) return;
            onCreate(newName.trim(), newCategory);
            setNewName('');
            setNewCategory('open');
          }}
        >
          <input
            aria-label={t('kunderSettings.pipelines.newStageName', { pipeline: pipeline.name })}
            placeholder={t('kunderSettings.pipelines.newStagePlaceholder')}
            value={newName}
            maxLength={100}
            onChange={(event) => setNewName(event.target.value)}
          />
          <select
            aria-label={t('kunderSettings.pipelines.columns.category')}
            value={newCategory}
            onChange={(event) => setNewCategory(event.target.value as StageCategory)}
          >
            {(Object.keys(CATEGORY_LABELS) as StageCategory[]).map((value) => (
              <option key={value} value={value}>
                {t(CATEGORY_LABELS[value])}
              </option>
            ))}
          </select>
          <button type="submit" className="button" disabled={busy || !newName.trim()}>
            {t('kunderSettings.pipelines.newStage')}
          </button>
        </form>
      )}
    </>
  );
}

interface StageRowProps {
  stage: StageSettings;
  deals: number;
  canEdit: boolean;
  busy: boolean;
  onUpdate: (changes: StageChanges) => void;
}

/** The editable cells of one stage; remounted (fresh drafts) when the stage changes. */
function StageRow({ stage, deals, canEdit, busy, onUpdate }: StageRowProps) {
  const { t } = useTranslation();
  const [name, setName] = useState(stage.name);
  const [probability, setProbability] = useState(
    stage.probability === null ? '' : String(stage.probability),
  );

  if (!canEdit) {
    return (
      <>
        <td>{stage.name}</td>
        <td>{t(CATEGORY_LABELS[stage.category])}</td>
        <td>
          {stage.probability === null
            ? ''
            : t('kunderSettings.pipelines.percent', { value: stage.probability })}
        </td>
        <td>{stage.color ? t(`settings.colors.${stage.color}` as never) : ''}</td>
        <td>{deals}</td>
      </>
    );
  }

  function saveName() {
    const next = name.trim();
    if (next && next !== stage.name) onUpdate({ name: next });
    else setName(stage.name);
  }

  function saveProbability() {
    const next = probability.trim() === '' ? null : Number(probability);
    if (next !== null && (!Number.isInteger(next) || next < 0 || next > 100)) {
      setProbability(stage.probability === null ? '' : String(stage.probability));
      return;
    }
    if (next !== stage.probability) onUpdate({ probability: next });
  }

  return (
    <>
      <td>
        <input
          aria-label={t('kunderSettings.pipelines.stageName', { name: stage.name })}
          value={name}
          maxLength={100}
          disabled={busy}
          onChange={(event) => setName(event.target.value)}
          onBlur={saveName}
          onKeyDown={(event) => {
            if (event.key === 'Enter') event.currentTarget.blur();
          }}
        />
      </td>
      <td>
        <select
          aria-label={t('kunderSettings.pipelines.stageCategory', { name: stage.name })}
          value={stage.category}
          disabled={busy}
          onChange={(event) => onUpdate({ category: event.target.value as StageCategory })}
        >
          {(Object.keys(CATEGORY_LABELS) as StageCategory[]).map((value) => (
            <option key={value} value={value}>
              {t(CATEGORY_LABELS[value])}
            </option>
          ))}
        </select>
      </td>
      <td>
        <input
          type="number"
          min={0}
          max={100}
          aria-label={t('kunderSettings.pipelines.stageProbability', { name: stage.name })}
          value={probability}
          disabled={busy}
          onChange={(event) => setProbability(event.target.value)}
          onBlur={saveProbability}
        />
      </td>
      <td>
        <ColorSelect
          label={t('kunderSettings.pipelines.stageColor', { name: stage.name })}
          value={stage.color}
          disabled={busy}
          onChange={(color) => onUpdate({ color })}
        />
      </td>
      <td>{deals}</td>
    </>
  );
}
