import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { createPublicConsentLink } from '@/features/mail/adminConsent';
import { AdminConsentKit } from '@/features/mail/AdminConsentKit';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import '@/pages/LoginPage.css';

const request = (domain: string | null) => createPublicConsentLink(domain ?? '');

/**
 * `/admin-consent` (#71), signed out: for people whose Microsoft 365 tenant blocks even
 * sign-in. The same link and message as the signed-in page; nothing is stored.
 */
export function PublicAdminConsentPage() {
  const { t } = useTranslation();
  useDocumentTitle(t('mail.adminConsent.public.title'));
  return (
    <main className="login">
      <div className="login__card login__card--wide">
        <h1 className="login__title">{t('mail.adminConsent.public.title')}</h1>
        <p>{t('mail.adminConsent.public.intro')}</p>
        <p>
          <strong>{t('mail.adminConsent.neverSends')}</strong>
        </p>
        <AdminConsentKit request={request} needsDomain />
        <p>
          <Link to="/login">{t('mail.adminConsent.public.toLogin')}</Link>
        </p>
      </div>
    </main>
  );
}

/**
 * `/admin-consent/result`: where Microsoft's redirect ends after the administrator's
 * answer. The administrator is usually not a CRM user, so the page needs no session.
 */
export function AdminConsentResultPage() {
  const { t } = useTranslation();
  const [search] = useSearchParams();
  useDocumentTitle(t('mail.adminConsent.result.title'));
  const status = search.get('status');
  const domain = search.get('domain');
  return (
    <main className="login">
      <div className="login__card login__card--wide">
        <h1 className="login__title">{t('mail.adminConsent.result.title')}</h1>
        {status === 'granted' ? (
          <>
            <p role="status">
              {domain
                ? t('mail.adminConsent.result.granted', { domain })
                : t('mail.adminConsent.result.grantedNoDomain')}
            </p>
            <p>{t('mail.adminConsent.result.grantedNext')}</p>
          </>
        ) : (
          <p role="alert">
            {status === 'denied'
              ? t('mail.adminConsent.result.denied')
              : t('mail.adminConsent.result.invalid')}
          </p>
        )}
      </div>
    </main>
  );
}
