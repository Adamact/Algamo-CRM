import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { TagSettings } from '@/api/settingsKunder';
import { SettingsDialog } from '@/features/settings/SettingsDialog';

interface MergeTagDialogProps {
  tag: TagSettings;
  tags: TagSettings[];
  busy: boolean;
  onMerge: (intoTagId: string) => void;
  onCancel: () => void;
}

/** "Slå ihop med…": every record with tag A gets tag B instead; A goes to the Papperskorg. */
export function MergeTagDialog({ tag, tags, busy, onMerge, onCancel }: MergeTagDialogProps) {
  const { t } = useTranslation();
  const selectId = useId();
  const [into, setInto] = useState('');
  const target = tags.find((candidate) => candidate.id === into);

  return (
    <SettingsDialog
      title={t('kunderSettings.tags.mergeTitle', { name: tag.name })}
      confirmLabel={t('kunderSettings.tags.merge')}
      busy={busy}
      invalid={!into}
      onConfirm={() => onMerge(into)}
      onCancel={onCancel}
    >
      <div className="kunder-settings__dialog-field">
        <label htmlFor={selectId}>{t('kunderSettings.tags.mergeInto')}</label>
        <select id={selectId} value={into} onChange={(event) => setInto(event.target.value)}>
          <option value="">{t('kunderSettings.tags.chooseTag')}</option>
          {tags
            .filter((candidate) => candidate.id !== tag.id)
            .map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {candidate.name}
              </option>
            ))}
        </select>
      </div>
      {target && (
        <p>
          {t('kunderSettings.tags.mergeExplain', {
            count: tag.usage,
            from: tag.name,
            to: target.name,
          })}
        </p>
      )}
    </SettingsDialog>
  );
}
