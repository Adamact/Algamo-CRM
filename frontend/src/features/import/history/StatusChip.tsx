import { useTranslation } from 'react-i18next';

import type { ImportBatch } from '@/api/imports';

import { historyStatus, STATUS_LABELS } from './historyLabels';

/** "Klar", "Pausad", "Ångrad", "Kan inte längre ångras", … (#61). */
export function StatusChip({ batch, now }: { batch: ImportBatch; now?: number }) {
  const { t } = useTranslation();
  const status = historyStatus(batch, now);
  return (
    <span className={`import-status import-status--${status}`}>{t(STATUS_LABELS[status])}</span>
  );
}
