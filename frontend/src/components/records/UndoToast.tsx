import { useTranslation } from 'react-i18next';

import { deleteRecords, restoreRecords } from '@/api/trash';
import { capitalize, entityLabel } from '@/components/records/entityLabels';
import { useToast } from '@/components/toast/Toast';
import { useOrg } from '@/org/useOrg';

const UNDO_MS = 10_000;

interface DeleteArgs {
  entityType: string;
  labelKey: string;
  ids: string[];
}

/**
 * Delete records and show "{Entitet} flyttades till papperskorgen" with "Ångra" for 10
 * seconds; Ångra restores them. Returns how many were deleted.
 */
export function useDeleteWithUndo(onChange?: () => void) {
  const { t } = useTranslation();
  const toast = useToast();
  const { organization } = useOrg();

  return async ({ entityType, labelKey, ids }: DeleteArgs): Promise<number> => {
    const { deleted } = await deleteRecords(organization.slug, entityType, ids);
    onChange?.();
    if (deleted === 0) return 0;
    const message =
      ids.length === 1
        ? t('trash.movedOne', {
            entity: capitalize(entityLabel(labelKey, 'definite', entityType)),
          })
        : t('trash.movedMany', { count: deleted });
    toast({
      message,
      duration: UNDO_MS,
      action: {
        label: t('trash.undo'),
        onClick: async () => {
          // The undo keeps a deleted parent in the Papperskorg ("Endast denna").
          await restoreRecords(organization.slug, entityType, ids, false);
          onChange?.();
        },
      },
    });
    return deleted;
  };
}
