import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type MergeEntity, type MergeOperation, useMergeOperations } from '@/api/merge';
import { usePermission } from '@/org/usePermission';

import { MergeWithPicker } from './MergeWithPicker';
import { UndoMergeDialog } from './UndoMergeDialog';

import './dedupe.css';

/**
 * The record page's merge actions (#63): "Slå ihop med…" and, once something was merged
 * into this record, "Sammanslagna poster" with "Ångra" for 30 days.
 */
export function MergeActions({ entity, recordId }: { entity: MergeEntity; recordId: string }) {
  const { t } = useTranslation();
  const canWrite = usePermission('records.write');
  const canDelete = usePermission('records.delete');
  const canMerge = canWrite && canDelete;
  const operations = useMergeOperations(entity, recordId);
  const [picking, setPicking] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const [undoing, setUndoing] = useState<MergeOperation | null>(null);
  const merged = (operations.data ?? []).filter((operation) => !operation.undone_at);

  return (
    <>
      {canMerge && (
        <button type="button" className="button" onClick={() => setPicking(true)}>
          {t('dedupe.picker.action')}
        </button>
      )}
      {merged.length > 0 && (
        <span className="merged-records">
          <button
            type="button"
            className="button button--link"
            aria-expanded={listOpen}
            onClick={() => setListOpen((open) => !open)}
          >
            {t('dedupe.mergedRecords.action', { count: merged.length })}
          </button>
          {listOpen && (
            <ul className="merged-records__list">
              {merged.map((operation) => (
                <li key={operation.id}>
                  <span>
                    {operation.merged_name ?? t('dedupe.unnamed')}
                    <span className="merge-dialog__muted">
                      {' '}
                      {t('dedupe.mergedRecords.when', {
                        date: operation.performed_at.slice(0, 10),
                        name: operation.performed_by_name ?? t('dedupe.someone'),
                      })}
                    </span>
                  </span>
                  {operation.may_undo && (
                    <button
                      type="button"
                      className="button button--link"
                      onClick={() => setUndoing(operation)}
                    >
                      {t('dedupe.undo')}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </span>
      )}
      {picking && (
        <MergeWithPicker entity={entity} recordId={recordId} onClose={() => setPicking(false)} />
      )}
      {undoing && <UndoMergeDialog operation={undoing} onClose={() => setUndoing(null)} />}
    </>
  );
}
