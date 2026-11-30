import { useTranslation } from 'react-i18next';

import { Can } from '@/org/Can';

import './records.css';

interface DeletedRecordBannerProps {
  onRestore: () => void;
  restoring?: boolean;
}

/**
 * On a deleted record's page: "Den här posten ligger i papperskorgen" and "Återställ".
 * The page shows its fields read-only while this banner is visible.
 */
export function DeletedRecordBanner({ onRestore, restoring = false }: DeletedRecordBannerProps) {
  const { t } = useTranslation();
  return (
    <div className="deleted-banner" role="status">
      <span>{t('trash.banner')}</span>
      <Can permission="records.restore_own">
        <button type="button" className="button" onClick={onRestore} disabled={restoring}>
          {t('trash.restore')}
        </button>
      </Can>
    </div>
  );
}
