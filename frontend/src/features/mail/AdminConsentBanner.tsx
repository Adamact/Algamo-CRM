import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { adminConsentKey, fetchAdminConsent } from '@/features/mail/adminConsent';
import { connectUrl, fetchMailAccount, mailAccountKey } from '@/features/mail/api';
import { useOrg } from '@/org/useOrg';

import './mail-banner.css';

/**
 * "IT har godkänt Älgamo CRM – anslut Outlook nu" (#71): for the member whose mailbox
 * waited for admin consent, and for the member who asked IT, once Microsoft has reported
 * the approval for this organization. The API decides who that is.
 */
export function AdminConsentBanner() {
  const { t } = useTranslation();
  const { organization, support } = useOrg();
  const card = useQuery({
    queryKey: mailAccountKey(organization.slug),
    queryFn: () => fetchMailAccount(organization.slug),
    staleTime: 5 * 60 * 1000,
    retry: false,
    // A support session (#33) never touches a mailbox; the API refuses it.
    enabled: !support,
  });
  // Only members without a working mailbox can be waiting for IT.
  const waiting = card.data?.state === 'not_connected' || card.data?.state === 'consent_required';
  const consent = useQuery({
    queryKey: adminConsentKey(organization.slug),
    queryFn: () => fetchAdminConsent(organization.slug),
    staleTime: 5 * 60 * 1000,
    retry: false,
    enabled: waiting,
  });
  if (!waiting || !consent.data?.banner) return null;
  return (
    <div className="mail-banner" role="status">
      <p>{t('mail.adminConsent.banner')}</p>
      <button
        type="button"
        className="button button--primary"
        onClick={() => window.location.assign(connectUrl(organization.slug))}
      >
        {t('mail.connect.connect')}
      </button>
    </div>
  );
}
