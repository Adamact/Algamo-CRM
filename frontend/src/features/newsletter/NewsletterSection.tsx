import { Fragment, type ReactNode, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  endExistingCustomer,
  type NewsletterConsent,
  type PersonNewsletter,
  usePersonNewsletter,
  useRefreshNewsletter,
} from '@/api/newsletter';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate, formatDateTime } from '@/lib/format';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import { ExistingCustomerDialog } from './ExistingCustomerDialog';
import { NewsletterStatusChip } from './NewsletterStatusChip';
import { OptOutDialog } from './OptOutDialog';
import './newsletter.css';

interface NewsletterSectionProps {
  personId: string;
  readOnly: boolean;
}

/**
 * "Nyhetsbrev" on a contact's record page (#139), below "Integritet": the status chip,
 * the consent proof, "Avregistrera" and the existing-customer basis. Members opt out;
 * IP address and user agent come only to admins (the API leaves them out for others).
 */
export function NewsletterSection({ personId, readOnly }: NewsletterSectionProps) {
  const { t } = useTranslation();
  const ids = useId();
  const newsletter = usePersonNewsletter(personId);

  return (
    <section className="record-page__group newsletter-section" aria-labelledby={`${ids}-title`}>
      <h2 id={`${ids}-title`}>{t('newsletter.section.title')}</h2>
      {newsletter.isPending && <p>{t('newsletter.section.loading')}</p>}
      {newsletter.isError && (
        <p role="alert">
          {newsletter.error instanceof ApiError &&
          newsletter.error.code === 'newsletter_not_configured'
            ? t('newsletter.section.notConfigured')
            : t('errors.generic')}
        </p>
      )}
      {newsletter.data && (
        <NewsletterDetails personId={personId} data={newsletter.data} readOnly={readOnly} />
      )}
    </section>
  );
}

function NewsletterDetails({
  personId,
  data,
  readOnly,
}: {
  personId: string;
  data: PersonNewsletter;
  readOnly: boolean;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshNewsletter();
  const canWrite = usePermission('records.write');
  const ids = useId();
  const [showProof, setShowProof] = useState(false);
  const [dialog, setDialog] = useState<'opt-out' | 'customer' | null>(null);
  const [busy, setBusy] = useState(false);
  const editable = canWrite && !readOnly;
  const consent = data.consent;
  const isCustomer = consent?.basis === 'existing_customer';

  async function done(result: PersonNewsletter, message: string) {
    setDialog(null);
    await refresh(personId, result);
    toast({ message });
  }

  async function endCustomer() {
    setBusy(true);
    try {
      await done(
        await endExistingCustomer(organization.slug, personId),
        t('newsletter.section.customerEnded'),
      );
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p className="newsletter-section__chip">
        <NewsletterStatusChip summary={data.summary} />
      </p>
      <button
        type="button"
        className="button"
        aria-expanded={showProof}
        aria-controls={`${ids}-proof`}
        onClick={() => setShowProof((open) => !open)}
      >
        {showProof ? t('newsletter.section.hideProof') : t('newsletter.section.showProof')}
      </button>
      {showProof && (
        <div id={`${ids}-proof`}>
          {consent ? <ConsentProof consent={consent} /> : <p>{t('newsletter.section.noProof')}</p>}
        </div>
      )}
      {editable && (
        <div className="newsletter-section__actions">
          {!data.suppressed && (
            <button type="button" className="button" onClick={() => setDialog('opt-out')}>
              {t('newsletter.section.optOut')}
            </button>
          )}
          {!data.suppressed && !consent && (
            <button type="button" className="button" onClick={() => setDialog('customer')}>
              {t('newsletter.section.markCustomer')}
            </button>
          )}
          {isCustomer && (
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void endCustomer()}
            >
              {t('newsletter.section.endCustomer')}
            </button>
          )}
        </div>
      )}
      {dialog === 'opt-out' && (
        <OptOutDialog
          personId={personId}
          onClose={() => setDialog(null)}
          onDone={(result) => void done(result, t('newsletter.section.optedOut'))}
        />
      )}
      {dialog === 'customer' && (
        <ExistingCustomerDialog
          personId={personId}
          onClose={() => setDialog(null)}
          onDone={(result) => void done(result, t('newsletter.section.customerSet'))}
        />
      )}
    </>
  );
}

const SOURCE_LABELS = {
  website_form: 'newsletter.proof.sources.website_form',
  crm_manual: 'newsletter.proof.sources.crm_manual',
  esp_import: 'newsletter.proof.sources.esp_import',
} as const satisfies Record<NewsletterConsent['source'], string>;

/** The proof of the live consent: source, times, the exact text and its version. */
function ConsentProof({ consent }: { consent: NewsletterConsent }) {
  const { t } = useTranslation();
  const isAdmin = usePermission('org.settings.update');
  const rows: [string, ReactNode][] = [
    [t('newsletter.proof.source'), t(SOURCE_LABELS[consent.source])],
  ];
  if (consent.requested_at) {
    rows.push([t('newsletter.proof.requestedAt'), formatDateTime(consent.requested_at)]);
  }
  if (consent.confirmed_at) {
    rows.push([t('newsletter.proof.confirmedAt'), formatDateTime(consent.confirmed_at)]);
  }
  if (consent.customer_since) {
    rows.push([t('newsletter.proof.customerSince'), formatDate(consent.customer_since)]);
  }
  if (consent.consent_text) {
    rows.push([t('newsletter.proof.consentText'), <blockquote>{consent.consent_text}</blockquote>]);
  }
  if (consent.consent_text_version) {
    rows.push([t('newsletter.proof.version'), consent.consent_text_version]);
  }
  // Admins only: the API leaves these out for others, and the page does not show them.
  if (isAdmin && consent.ip_address) {
    rows.push([t('newsletter.proof.ipAddress'), consent.ip_address]);
  }
  if (isAdmin && consent.user_agent) {
    rows.push([t('newsletter.proof.userAgent'), consent.user_agent]);
  }
  return (
    <dl className="newsletter-proof">
      {rows.map(([label, value]) => (
        <Fragment key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </Fragment>
      ))}
    </dl>
  );
}
