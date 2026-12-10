import { type ChangeEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { RowActionChoice, StagedRow } from '@/api/imports';

import type { RowPlace } from './issueLabels';
import { planChip, recordHref } from './planLabels';

type Choice = 'auto' | 'create' | 'update' | 'skip';

const CHOICES: readonly Choice[] = ['auto', 'create', 'update', 'skip'];

const CHOICE_LABELS = {
  auto: 'imports.review.action.choices.auto',
  create: 'imports.review.action.choices.create',
  update: 'imports.review.action.choices.update',
  skip: 'imports.review.action.choices.skip',
} as const satisfies Record<Choice, string>;

/** The row's current choice in the dropdown. */
function choiceOf(row: StagedRow): Choice {
  if (!row.action_overridden) return 'auto';
  if (row.planned_action === 'create') return 'create';
  if (row.planned_action === 'skip') return 'skip';
  return 'update';
}

interface ActionCellProps {
  slug: string;
  row: StagedRow;
  here: RowPlace | undefined;
  readOnly: boolean;
  /** The row's update diff is shown below it. */
  expanded: boolean;
  /** The panel below the grid that shows the diff. */
  diffPanelId: string;
  onToggleDiff: () => void;
  onChoose: (choice: RowActionChoice) => Promise<void>;
  /** "Uppdatera befintlig…": open the record picker. */
  onPickRecord: () => void;
}

/**
 * The "Åtgärd" column (#59): what the import does with the row ("Ny", "Uppdaterar:
 * Exempel Grossisten AB" linking to the record in a new tab, "Hoppas över (dubblett av
 * rad 12)", …), the override dropdown and, for an update, "Visa ändringar".
 */
export function ActionCell({
  slug,
  row,
  here,
  readOnly,
  expanded,
  diffPanelId,
  onToggleDiff,
  onChoose,
  onPickRecord,
}: ActionCellProps) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const chip = planChip(row, t, here);
  const possibleDuplicate = row.issues.some((issue) => issue.code === 'possible_duplicate');
  const isUpdate = row.planned_action === 'update' || row.planned_action === 'restore_and_update';
  const excluded = row.status === 'excluded';
  const stub = row.match_reason === 'stub';

  async function change(event: ChangeEvent<HTMLSelectElement>) {
    const value = event.target.value as Choice;
    if (value === 'update') {
      onPickRecord();
      return;
    }
    setSaving(true);
    try {
      await onChoose({ action: value });
    } catch {
      // ReviewStep shows the error.
    } finally {
      setSaving(false);
    }
  }

  return (
    <td className="import-review__plan">
      <span className={`import-plan__chip import-plan__chip--${chip.tone}`}>
        {chip.record ? (
          <a
            href={recordHref(slug, row.entity_type, chip.record.id)}
            target="_blank"
            rel="noreferrer"
            aria-label={t('imports.review.action.openRecord', { name: chip.text })}
          >
            {chip.text}
          </a>
        ) : (
          chip.text
        )}
      </span>
      {row.action_overridden && (
        <span className="import-plan__tag">{t('imports.review.action.chosen')}</span>
      )}
      {possibleDuplicate && !row.action_overridden && (
        <span className="import-plan__tag import-plan__tag--warning">
          {t('imports.review.action.possibleDuplicate')}
        </span>
      )}
      {!readOnly && !excluded && !stub && (
        <select
          className="import-plan__choice"
          aria-label={t('imports.review.action.label', { row: row.source_row_number })}
          value={choiceOf(row)}
          disabled={saving}
          onChange={(event) => void change(event)}
        >
          {CHOICES.map((choice) => (
            <option key={choice} value={choice}>
              {t(CHOICE_LABELS[choice])}
            </option>
          ))}
        </select>
      )}
      {isUpdate && !excluded && (
        <button
          type="button"
          className="button button--small import-plan__diff-toggle"
          aria-expanded={expanded}
          aria-controls={expanded ? diffPanelId : undefined}
          onClick={onToggleDiff}
        >
          {t(expanded ? 'imports.review.action.hideDiff' : 'imports.review.action.showDiff')}
        </button>
      )}
    </td>
  );
}
