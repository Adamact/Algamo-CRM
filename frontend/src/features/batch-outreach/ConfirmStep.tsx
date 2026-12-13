import { useTranslation } from 'react-i18next';

import type { BatchDetail } from '@/api/outreachBatches';

import { SendingLimitsWarning } from './SendingLimitsWarning';

interface ConfirmStepProps {
  batch: BatchDetail;
  busy: boolean;
  error: string | null;
  onBack: () => void;
  onCreate: () => void;
}

/** Step 4, "Bekräfta": nothing is sent; the button says "Skapa {n} utkast", never "Skicka". */
export function ConfirmStep({ batch, busy, error, onBack, onCreate }: ConfirmStepProps) {
  const { t } = useTranslation();
  const count = batch.items.filter((item) => item.skip_reason === null).length;
  return (
    <div className="batch-outreach__step">
      <p className="batch-outreach__summary">{t('batchOutreach.confirm.summary', { count })}</p>
      <SendingLimitsWarning />
      {error && <p role="alert">{error}</p>}
      <div className="batch-outreach__actions">
        <button type="button" className="button" onClick={onBack}>
          {t('batchOutreach.back')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy || count === 0}
          onClick={onCreate}
        >
          {t('batchOutreach.confirm.create', { count })}
        </button>
      </div>
    </div>
  );
}
