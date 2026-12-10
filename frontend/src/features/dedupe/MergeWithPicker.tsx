import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useDebounced } from '@/api/duplicates';
import type { MergeEntity } from '@/api/merge';
import { searchRecords } from '@/api/search';
import { SettingsDialog } from '@/features/settings/SettingsDialog';
import { useOrg } from '@/org/useOrg';

import { MergeDialog } from './MergeDialog';

interface MergeWithPickerProps {
  entity: MergeEntity;
  recordId: string;
  onClose: () => void;
}

/** "Slå ihop med…" (#63): find the other record by name, then the merge dialog. */
export function MergeWithPicker({ entity, recordId, onClose }: MergeWithPickerProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const inputId = useId();
  const [text, setText] = useState('');
  const [chosen, setChosen] = useState<string | null>(null);
  const [other, setOther] = useState<string | null>(null);
  const q = useDebounced(text.trim(), 250);
  const results = useQuery({
    queryKey: ['org', organization.slug, 'merge-search', entity, q],
    queryFn: ({ signal }) => searchRecords(organization.slug, q, signal),
    enabled: q.length >= 2,
    select: (data) => data.groups[entity].filter((record) => record.id !== recordId),
  });
  // A choice no longer among the results does not count.
  const picked = results.data?.some((record) => record.id === chosen) ? chosen : null;

  if (other) {
    return <MergeDialog entity={entity} aId={recordId} bId={other} onCancel={onClose} />;
  }
  return (
    <SettingsDialog
      title={t('dedupe.picker.title')}
      confirmLabel={t('dedupe.picker.next')}
      invalid={!picked}
      onConfirm={() => setOther(picked)}
      onCancel={onClose}
    >
      <div className="merge-picker">
        <label htmlFor={inputId}>{t('dedupe.picker.search')}</label>
        <input
          id={inputId}
          type="search"
          autoFocus
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        {results.data && results.data.length === 0 && <p>{t('dedupe.picker.none')}</p>}
        {results.data && results.data.length > 0 && (
          <ul className="merge-picker__results">
            {results.data.map((record) => (
              <li key={record.id}>
                <label className="merge-dialog__option">
                  <input
                    type="radio"
                    name="merge-with"
                    checked={chosen === record.id}
                    onChange={() => setChosen(record.id)}
                  />
                  <span>
                    {record.name}
                    {record.entity_type === 'company' && record.city && (
                      <span className="merge-dialog__muted"> · {record.city}</span>
                    )}
                    {record.entity_type === 'person' && record.company && (
                      <span className="merge-dialog__muted"> · {record.company}</span>
                    )}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        )}
      </div>
    </SettingsDialog>
  );
}
