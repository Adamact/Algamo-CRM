import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { InvitationWithLink } from '@/api/invitations';
import { invitationBody, invitationMailto } from '@/lib/mailto';
import { useOrg } from '@/org/useOrg';

/**
 * The link of a new or rotated invitation, shown once: copy it, copy the whole message,
 * or open it in the user's own mail client. Nothing is sent by the CRM (R1).
 */
export function InvitationLink({ created }: { created: InvitationWithLink }) {
  const { organization } = useOrg();
  return (
    <InvitationLinkView
      created={created}
      organizationName={organization.name}
      timeZone={organization.time_zone}
    />
  );
}

/** The same, outside an organization's pages (the platform admin's first owner, #28). */
export function InvitationLinkView({
  created,
  organizationName,
  timeZone,
}: {
  created: InvitationWithLink;
  organizationName: string;
  timeZone: string;
}) {
  const { t } = useTranslation();
  const linkId = useId();
  const [copied, setCopied] = useState<'link' | 'message' | null>(null);

  const mail = {
    to: created.invitation.email,
    organization: organizationName,
    link: created.url,
    expiresAt: created.invitation.expires_at,
    timeZone,
    message: created.invitation.message,
  };
  const { href, messageDropped } = invitationMailto(mail);

  async function copy(kind: 'link' | 'message') {
    await navigator.clipboard.writeText(kind === 'link' ? created.url : invitationBody(mail));
    setCopied(kind);
  }

  return (
    <div className="invitation-link">
      <p className="members__hint">{t('invitations.linkOnce')}</p>
      <label htmlFor={linkId}>{t('invitations.linkLabel')}</label>
      <input
        id={linkId}
        type="text"
        readOnly
        value={created.url}
        className="invitation-link__url"
        onFocus={(event) => event.currentTarget.select()}
      />
      <div className="dialog__actions invitation-link__actions">
        <button type="button" className="button" onClick={() => void copy('link')}>
          {t('invitations.copyLink')}
        </button>
        <button type="button" className="button" onClick={() => void copy('message')}>
          {t('invitations.copyMessage')}
        </button>
        <a className="button button--primary" href={href}>
          {t('invitations.openInMail')}
        </a>
      </div>
      {copied && (
        <p className="members__hint" role="status">
          {t('invitations.copied')}
        </p>
      )}
      {messageDropped && <p className="members__warning">{t('invitations.messageDropped')}</p>}
    </div>
  );
}
