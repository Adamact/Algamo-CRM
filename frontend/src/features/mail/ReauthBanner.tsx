import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { connectUrl, fetchMailAccount, mailAccountKey } from '@/features/mail/api';
import { useOrg } from '@/org/useOrg';

import './mail-banner.css';

/**
 * "Din Outlook-anslutning behöver förnyas …" (#70), in every organization the mailbox
 * feeds. The card is the signed-in user's own, so only the mailbox's owner sees this.
 */
export function ReauthBanner() {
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
  if (!card.data?.needs_reauth || !card.data.linked_here) return null;
  // Waiting for an IT administrator (#71): signing in again cannot help; the E-post
  // card links to the guide and AdminConsentBanner announces the approval.
  if (card.data.state === 'consent_required') return null;
  return (
    <div className="mail-banner" role="status">
      <p>{t('mail.lifecycle.reauthBanner')}</p>
      <button
        type="button"
        className="button button--primary"
        onClick={() => window.location.assign(connectUrl(organization.slug))}
      >
        {t('mail.connect.reconnect')}
      </button>
    </div>
  );
}
