import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { fetchMembershipExpiry, membershipExpiryKey } from '@/api/members';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';
import { expiringMembersPath } from '@/pages/settings/members/paths';

import '@/features/mail/mail-banner.css';

/**
 * "3 medlemskap upphör inom 14 dagar" (#32), for admins and owners only: a reminder in the
 * app, since the CRM sends no email (R1). Links to the members whose access is ending,
 * where the Överlämning of each one starts. Also says when an owner's date has passed but
 * the membership stays because the organization must keep one owner.
 */
export function MembershipExpiryBanner() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canManage = usePermission('members.manage');
  const expiry = useQuery({
    queryKey: membershipExpiryKey(organization.slug),
    queryFn: () => fetchMembershipExpiry(organization.slug),
    staleTime: 5 * 60 * 1000,
    retry: false,
    enabled: canManage,
  });
  if (!canManage || !expiry.data) return null;
  const { expiring, overdue_owners: overdueOwners, within_days: days } = expiry.data;
  if (expiring === 0 && overdueOwners === 0) return null;
  return (
    <div className="mail-banner" role="status">
      <p>
        {expiring > 0 && t('members.expiry.banner', { count: expiring, days })}
        {expiring > 0 && overdueOwners > 0 && ' '}
        {overdueOwners > 0 && t('members.expiry.lastOwner')}
      </p>
      <Link className="button" to={expiringMembersPath(organization.slug)}>
        {t('members.expiry.show')}
      </Link>
    </div>
  );
}
