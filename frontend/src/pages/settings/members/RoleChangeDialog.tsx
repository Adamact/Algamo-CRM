import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useFocusTrap } from '@/lib/useFocusTrap';
import type { Member } from '@/api/members';
import { useOrg } from '@/org/useOrg';
import { handoverPath } from '@/pages/settings/members/paths';
import {
  isOwnerRole,
  isReadOnlyRole,
  type Role,
  roleDescription,
  roleLabel,
  ROLES,
} from '@/org/roles';
import { usePermission } from '@/org/usePermission';

import '@/components/records/records.css';

interface RoleChangeDialogProps {
  member: Member;
  /** "Återaktivera" uses the same picker, starting at the previous role. */
  initialRole?: Role;
  confirmLabel: string;
  onConfirm: (role: Role) => void;
  onCancel: () => void;
}

/** The role picker with each role's description. Ägare only for owners. */
export function RoleChangeDialog({
  member,
  initialRole,
  confirmLabel,
  onConfirm,
  onCancel,
}: RoleChangeDialogProps) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onCancel);
  const { t } = useTranslation();
  const canGrantOwner = usePermission('members.manage_owners');
  const [selected, setSelected] = useState<Role>(initialRole ?? member.role);
  const titleId = useId();
  const { organization } = useOrg();
  // Changing to Läsare someone responsible for records: they could not edit them.
  const readOnlyWarning =
    isReadOnlyRole(selected) && member.owned_records > 0
      ? t('members.readOnlyWarning', { name: member.name, count: member.owned_records })
      : null;

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId} className="members__dialog-title">
          {t('members.changeRoleTitle', { name: member.name })}
        </h2>
        <fieldset className="members__roles">
          {ROLES.map((option) => (
            <label key={option} className="members__role-option">
              <input
                type="radio"
                name="role"
                value={option}
                checked={selected === option}
                disabled={isOwnerRole(option) && !canGrantOwner}
                onChange={() => setSelected(option)}
              />
              <span>
                <strong>{roleLabel(option)}</strong>
                <span className="members__role-description">{roleDescription(option)}</span>
              </span>
            </label>
          ))}
        </fieldset>
        {readOnlyWarning && (
          <p className="members__warning" role="alert">
            {readOnlyWarning}{' '}
            <Link to={handoverPath(organization.slug, member.user_id)}>{t('handover.first')}</Link>
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('members.cancel')}
          </button>
          <button
            type="button"
            className="button button--primary"
            onClick={() => onConfirm(selected)}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
