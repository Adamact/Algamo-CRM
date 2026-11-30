import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { Member } from '@/api/members';

import '@/components/records/records.css';

interface DeactivateDialogProps {
  member: Member;
  /** Leaving one's own organization uses the same confirmation. */
  leaving?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** "Inaktivera {namn}? Personen förlorar åtkomst direkt. Poster och historik finns kvar." */
export function DeactivateDialog({
  member,
  leaving = false,
  onConfirm,
  onCancel,
}: DeactivateDialogProps) {
  const { t } = useTranslation();
  const textId = useId();
  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="alertdialog" aria-modal="true" aria-describedby={textId}>
        <p id={textId}>
          {leaving
            ? t('members.leaveConfirm')
            : t('members.deactivateConfirm', { name: member.name })}
        </p>
        {member.owned_records > 0 && (
          <p className="members__warning">
            {t('members.ownedRecords', { count: member.owned_records })}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('members.cancel')}
          </button>
          <button type="button" className="button button--primary" onClick={onConfirm}>
            {leaving ? t('members.leave') : t('members.deactivate')}
          </button>
        </div>
      </div>
    </div>
  );
}
