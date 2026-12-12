import { useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useFocusTrap } from '@/lib/useFocusTrap';
import type { Member } from '@/api/members';
import { useOrg } from '@/org/useOrg';
import { handoverPath } from '@/pages/settings/members/paths';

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
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onCancel);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const textId = useId();
  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog"
        role="alertdialog"
        aria-modal="true"
        aria-describedby={textId}
      >
        <p id={textId}>
          {leaving
            ? t('members.leaveConfirm')
            : t('members.deactivateConfirm', { name: member.name })}
        </p>
        {member.owned_records > 0 && (
          <p className="members__warning">
            {t('members.ownedRecords', { count: member.owned_records })}{' '}
            <Link to={handoverPath(organization.slug, member.user_id)}>{t('handover.first')}</Link>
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
