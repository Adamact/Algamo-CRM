import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import { applyUpdate, onUpdateAvailable } from '@/lib/serviceWorker';

/** One week: the toast stays until the user acts or closes it. */
const UPDATE_TOAST_MS = 7 * 24 * 60 * 60 * 1000;

/** "En ny version finns – Uppdatera" once a newer build's worker is waiting (#133). */
export function useUpdateToast(): void {
  const { t } = useTranslation();
  const toast = useToast();
  useEffect(
    () =>
      onUpdateAvailable(() =>
        toast({
          message: t('pwa.update.message'),
          action: { label: t('pwa.update.action'), onClick: applyUpdate },
          duration: UPDATE_TOAST_MS,
        }),
      ),
    [t, toast],
  );
}
