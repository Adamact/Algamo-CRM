import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  consentErrorMessage,
  type ConsentLink,
  itMailto,
  itMessage,
} from '@/features/mail/adminConsent';
import { ApiError } from '@/lib/api';

import './admin-consent.css';

interface AdminConsentKitProps {
  /** Asks the API for the link; the signed-in variant also records the request. */
  request: (domain: string | null) => Promise<ConsentLink>;
  /** "Organisationens domän" is shown when the tenant is unknown. */
  needsDomain: boolean;
  defaultDomain?: string;
  onCreated?: () => void;
}

/**
 * The link and the message for IT (#71), shared by the signed-in and the public page:
 * "Kopiera länk till IT-administratören", "Kopiera meddelande till IT" and, when the
 * text fits in a mailto URL, "Öppna i e-post". The CRM never sends it (R1).
 */
export function AdminConsentKit({
  request,
  needsDomain,
  defaultDomain = '',
  onCreated,
}: AdminConsentKitProps) {
  const { t } = useTranslation();
  const ids = { domain: useId(), link: useId() };
  const [domain, setDomain] = useState(defaultDomain);
  const [link, setLink] = useState<ConsentLink | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<'link' | 'message' | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setCopied(null);
    try {
      setLink(await request(needsDomain ? domain.trim() : null));
      onCreated?.();
    } catch (caught) {
      setLink(null);
      setError(consentErrorMessage(caught instanceof ApiError ? caught.code : undefined));
    } finally {
      setBusy(false);
    }
  }

  async function copy(kind: 'link' | 'message') {
    if (!link) return;
    await navigator.clipboard.writeText(kind === 'link' ? link.url : itMessage(link));
    setCopied(kind);
  }

  const mailto = link ? itMailto(link) : null;

  return (
    <div className="admin-consent__kit">
      <form className="admin-consent__form" onSubmit={onSubmit} noValidate>
        {needsDomain && (
          <>
            <label htmlFor={ids.domain}>{t('mail.adminConsent.domainLabel')}</label>
            <input
              id={ids.domain}
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              value={domain}
              onChange={(event) => setDomain(event.target.value)}
            />
          </>
        )}
        <button
          type="submit"
          className="button button--primary"
          disabled={busy || (needsDomain && !domain.trim())}
        >
          {t('mail.adminConsent.createLink')}
        </button>
      </form>

      {error && (
        <p className="admin-consent__error" role="alert">
          {error}
        </p>
      )}

      {link && (
        <div className="admin-consent__link">
          <p>{t('mail.adminConsent.shareHint')}</p>
          <label htmlFor={ids.link}>
            {link.domain
              ? t('mail.adminConsent.linkFor', { domain: link.domain })
              : t('mail.adminConsent.copyLink')}
          </label>
          <input
            id={ids.link}
            type="text"
            readOnly
            value={link.url}
            onFocus={(event) => event.target.select()}
          />
          <div className="admin-consent__actions">
            <button type="button" className="button" onClick={() => void copy('link')}>
              {t('mail.adminConsent.copyLink')}
            </button>
            <button type="button" className="button" onClick={() => void copy('message')}>
              {t('mail.adminConsent.copyMessage')}
            </button>
            {mailto && (
              <a className="button" href={mailto}>
                {t('mail.adminConsent.openMail')}
              </a>
            )}
          </div>
          <p role="status" aria-live="polite">
            {copied && t('mail.adminConsent.copied')}
          </p>
        </div>
      )}
    </div>
  );
}
