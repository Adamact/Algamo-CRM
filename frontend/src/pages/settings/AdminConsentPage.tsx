import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { PageHeader } from '@/components/shell/PageHeader';
import {
  adminConsentKey,
  type ConsentReason,
  createConsentLink,
  fetchAdminConsent,
  scopeLabel,
} from '@/features/mail/adminConsent';
import { AdminConsentKit } from '@/features/mail/AdminConsentKit';
import { connectUrl } from '@/features/mail/api';
import { useSession } from '@/lib/session';
import { orgPath, useOrg } from '@/org/useOrg';

const REASON_TEXT = {
  request_sent: 'mail.adminConsent.reasons.request_sent',
  not_assigned: 'mail.adminConsent.reasons.not_assigned',
} as const;

const STATUS_TEXT = {
  requested: 'mail.adminConsent.status.requested',
  granted: 'mail.adminConsent.status.granted',
  denied: 'mail.adminConsent.status.denied',
} as const;

/** Personal Microsoft accounts have no administrator: never suggested as the domain. */
const PERSONAL = /^(outlook|hotmail|live|msn)\.[a-z.]+$/;

function suggestedDomain(email: string | undefined): string {
  const domain = email?.split('@')[1]?.toLowerCase() ?? '';
  return PERSONAL.test(domain) ? '' : domain;
}

/**
 * Inställningar → E-post → "Din organisation kräver godkännande av en IT-administratör"
 * (#71): where the connect flow lands when Microsoft answers "Need admin approval".
 */
export function AdminConsentPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const session = useSession();
  const queryClient = useQueryClient();
  const [search] = useSearchParams();
  const key = adminConsentKey(organization.slug);
  const overview = useQuery({ queryKey: key, queryFn: () => fetchAdminConsent(organization.slug) });
  const request = useCallback(
    (domain: string | null) => createConsentLink(organization.slug, domain),
    [organization.slug],
  );
  const refresh = useCallback(
    () => void queryClient.invalidateQueries({ queryKey: adminConsentKey(organization.slug) }),
    [queryClient, organization.slug],
  );

  const emailPath = orgPath(organization.slug, '/settings/email');
  const header = (
    <PageHeader
      title={t('mail.adminConsent.title')}
      breadcrumbs={[{ label: t('mail.connect.pageTitle'), to: emailPath }]}
    />
  );
  if (overview.isPending || session.isPending) return header;
  if (overview.isError) {
    return (
      <>
        {header}
        <p role="alert">{t('errors.generic')}</p>
      </>
    );
  }

  const data = overview.data;
  const reason = (search.get('reason') ?? data.reason) as ConsentReason | null;
  const reasonText =
    reason === 'request_sent' || reason === 'not_assigned' ? REASON_TEXT[reason] : null;

  return (
    <>
      {header}
      <div className="admin-consent">
        {data.banner && (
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
        )}

        <p>{t('mail.adminConsent.intro')}</p>
        {reasonText && <p role="status">{t(reasonText)}</p>}

        <section aria-labelledby="admin-consent-permissions">
          <h2 id="admin-consent-permissions">{t('mail.adminConsent.permissionsTitle')}</h2>
          <ul className="admin-consent__scopes">
            {data.scopes.map((scope) => (
              <li key={scope}>
                <code>{scope}</code>: {scopeLabel(scope)}
              </li>
            ))}
          </ul>
          <p className="admin-consent__never">{t('mail.adminConsent.neverSends')}</p>
        </section>

        <section aria-labelledby="admin-consent-share">
          <h2 id="admin-consent-share">{t('mail.adminConsent.shareTitle')}</h2>
          {data.configured ? (
            <AdminConsentKit
              request={request}
              needsDomain={!data.tenant_known}
              defaultDomain={suggestedDomain(session.data?.user.email)}
              onCreated={refresh}
            />
          ) : (
            <p role="alert">{t('mail.connect.errors.notConfigured')}</p>
          )}
        </section>

        {data.consents.length > 0 && (
          <section aria-labelledby="admin-consent-requests">
            <h2 id="admin-consent-requests">
              {t('mail.adminConsent.requestsTitle', { org: organization.name })}
            </h2>
            <ul className="admin-consent__requests">
              {data.consents.map((consent) => (
                <li key={consent.id}>
                  <span>{consent.tenant_domain ?? t('mail.adminConsent.unknownDomain')}</span>
                  <span>{t(STATUS_TEXT[consent.status])}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        <p>
          <Link to={emailPath}>{t('mail.adminConsent.back')}</Link>
        </p>
      </div>
    </>
  );
}
