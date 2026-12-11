import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { fetchUndoPlan, type MergeOperation, relationTotal, undoMerge } from '@/api/merge';
import { useToast } from '@/components/toast/Toast';
import { SettingsDialog } from '@/features/settings/SettingsDialog';
import { useOrg } from '@/org/useOrg';

import { problem } from './problem';

interface UndoMergeDialogProps {
  operation: MergeOperation;
  onClose: () => void;
}

/** "Ångra sammanslagning" (#63): what goes back, what stays, then the undo (#62). */
export function UndoMergeDialog({ operation, onClose }: UndoMergeDialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const plan = useQuery({
    queryKey: ['org', slug, 'undo-plan', operation.id],
    queryFn: () => fetchUndoPlan(slug, operation.id),
    retry: false,
    gcTime: 0,
  });

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await undoMerge(slug, operation.id);
      await Promise.all(
        ['records', 'record', 'duplicate-pairs', 'merge-operations', 'timeline'].map((part) =>
          queryClient.invalidateQueries({ queryKey: ['org', slug, part] }),
        ),
      );
      toast({ message: t('dedupe.undoMerge.done', { name: operation.merged_name ?? '' }) });
      onClose();
    } catch (err) {
      setError(problem(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <SettingsDialog
      title={t('dedupe.undoMerge.title', { name: operation.merged_name ?? '' })}
      confirmLabel={t('dedupe.undoMerge.confirm')}
      busy={busy}
      invalid={!plan.data}
      onConfirm={() => void submit()}
      onCancel={onClose}
    >
      {plan.isPending && <p>{t('dedupe.loading')}</p>}
      {plan.isError && <p role="alert">{problem(plan.error)}</p>}
      {plan.data && (
        <div className="merge-dialog">
          <p>{t('dedupe.undoMerge.back', { count: relationTotal(plan.data.relations_back) })}</p>
          {relationTotal(plan.data.relations_staying) > 0 && (
            <p>
              {t('dedupe.undoMerge.staying', {
                count: relationTotal(plan.data.relations_staying),
              })}
            </p>
          )}
          {plan.data.field_conflicts.length > 0 && (
            <p className="merge-dialog__muted">{t('dedupe.undoMerge.fieldConflicts')}</p>
          )}
          {plan.data.key_conflicts.length > 0 && (
            <p className="merge-dialog__muted">{t('dedupe.undoMerge.keyConflicts')}</p>
          )}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
    </SettingsDialog>
  );
}
