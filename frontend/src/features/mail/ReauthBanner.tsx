import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { connectUrl, fetchMailAccount, mailAccountKey } from '@/features/mail/api';
import { fetchGmailCard, gmailCardKey, gmailConnectUrl } from '@/features/mail/gmail/api';
import { fetchImapCard, imapCardKey } from '@/features/mail/imap/api';
import { orgPath, useOrg } from '@/org/useOrg';

import './mail-banner.css';

/**
 * "Din Outlook-anslutning behöver förnyas …" (#70), in every organization the mailbox
 * feeds; for an IMAP mailbox (#126) "IMAP-inloggningen misslyckades – uppdatera
 * lösenordet", with a link to the password field on Inställningar → E-post; for a Gmail
 * mailbox (#125) "Gmail-anslutningen har gått ut" with **Återanslut**. The card is the
 * signed-in user's own, so only the mailbox's owner sees this.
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
  // An IMAP mailbox whose server refused the stored password (#126).
  const imap = useQuery({
    queryKey: imapCardKey(organization.slug),
    queryFn: () => fetchImapCard(organization.slug),
    staleTime: 5 * 60 * 1000,
    retry: false,
    enabled: !support,
  });
  // A Gmail mailbox whose grant Google no longer accepts (#125).
  const gmail = useQuery({
    queryKey: gmailCardKey(organization.slug),
    queryFn: () => fetchGmailCard(organization.slug),
    staleTime: 5 * 60 * 1000,
    retry: false,
    enabled: !support,
  });
  if (gmail.data?.needs_reauth && gmail.data.linked_here) {
    return (
      <div className="mail-banner" role="status">
        <p>{t('mail.gmail.reauthBanner')}</p>
        <button
          type="button"
          className="button button--primary"
          onClick={() => window.location.assign(gmailConnectUrl(organization.slug))}
        >
          {t('mail.gmail.reconnect')}
        </button>
      </div>
    );
  }
  if (imap.data?.needs_reauth && imap.data.linked_here) {
    return (
      <div className="mail-banner" role="status">
        <p>{t('mail.imap.reauthBanner')}</p>
        <Link className="button button--primary" to={orgPath(organization.slug, '/settings/email')}>
          {t('mail.imap.updatePassword')}
        </Link>
      </div>
    );
  }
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
