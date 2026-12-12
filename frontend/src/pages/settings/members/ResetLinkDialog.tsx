import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';
import type { ResetLink } from '@/api/adminUsers';
import { mailtoUrl } from '@/lib/mailto';

import '@/components/records/records.css';
import './members.css';

/**
 * A password reset link made by an admin, shown once: copy it or open a prefilled
 * message in the admin's own mail client. The CRM never sends it (R1).
 */
export function ResetLinkDialog({
  name,
  email,
  link,
  onClose,
}: {
  name: string;
  email: string;
  link: ResetLink;
  onClose: () => void;
}) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const ids = { title: useId(), link: useId() };
  const [copied, setCopied] = useState(false);
  const minutes = link.expires_in_minutes;
  const body = t('resetLink.mail.body', { link: link.url, minutes });

  async function copy() {
    await navigator.clipboard.writeText(link.url);
    setCopied(true);
  }

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog invite-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={ids.title}
      >
        <h2 id={ids.title} className="members__dialog-title">
          {t('resetLink.titleFor', { name })}
        </h2>
        <div className="invitation-link">
          <p className="members__hint">{t('resetLink.intro', { name, minutes })}</p>
          <label htmlFor={ids.link}>{t('resetLink.label')}</label>
          <input
            id={ids.link}
            type="text"
            readOnly
            value={link.url}
            className="invitation-link__url"
            onFocus={(event) => event.currentTarget.select()}
          />
          <div className="dialog__actions invitation-link__actions">
            <button type="button" className="button" onClick={() => void copy()}>
              {t('invitations.copyLink')}
            </button>
            <a
              className="button button--primary"
              href={mailtoUrl(email, t('resetLink.mail.subject'), body)}
            >
              {t('invitations.openInMail')}
            </a>
          </div>
          {copied && (
            <p className="members__hint" role="status">
              {t('invitations.copied')}
            </p>
          )}
        </div>
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('invitations.close')}
          </button>
        </div>
      </div>
    </div>
  );
}
