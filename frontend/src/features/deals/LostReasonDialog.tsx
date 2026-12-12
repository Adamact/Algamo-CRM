import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';

interface LostReasonDialogProps {
  /** "Spara": the move goes ahead with this (optional) reason. */
  onSave: (reason: string | null) => void;
  /** "Avbryt": the move is cancelled. */
  onCancel: () => void;
}

/**
 * "Varför förlorades affären?" before a deal moves to a lost stage. Exported for the
 * record page (#39) and the kanban (#45).
 */
export function LostReasonDialog({ onSave, onCancel }: LostReasonDialogProps) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onCancel);
  const { t } = useTranslation();
  const titleId = useId();
  const fieldId = useId();
  const [reason, setReason] = useState('');

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId} className="company-dialog__title">
          {t('deals.lostTitle')}
        </h2>
        <label htmlFor={fieldId}>{t('fields.deal.lost_reason.label')}</label>
        <textarea
          id={fieldId}
          rows={3}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('companies.cancel')}
          </button>
          <button
            type="button"
            className="button button--primary"
            onClick={() => onSave(reason.trim() || null)}
          >
            {t('companies.save')}
          </button>
        </div>
      </div>
    </div>
  );
}
