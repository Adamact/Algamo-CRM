import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { type Permission, usePermission } from '@/org/usePermission';

interface CanProps {
  permission: Permission;
  /** `hide` (default) removes the controls; `disable` shows them disabled with a tooltip. */
  mode?: 'hide' | 'disable';
  children: ReactNode;
}

/**
 * Shows controls only to members with the permission. With `mode="disable"` the controls
 * stay visible but disabled, with "Du har bara läsbehörighet" for members who cannot
 * change anything and "Du saknar behörighet för detta." otherwise. The server always
 * checks again.
 */
export function Can({ permission, mode = 'hide', children }: CanProps) {
  const { t } = useTranslation();
  const allowed = usePermission(permission);
  const canWrite = usePermission('records.write');

  if (allowed) return <>{children}</>;
  if (mode === 'hide') return null;

  const reason = canWrite ? t('tenancy.forbidden') : t('tenancy.readOnly');
  return (
    <span className="can-disabled" title={reason}>
      {/* A disabled fieldset disables every control inside it. */}
      <fieldset disabled className="can-disabled__fieldset">
        {children}
      </fieldset>
    </span>
  );
}
