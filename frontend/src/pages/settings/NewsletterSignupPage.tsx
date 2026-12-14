import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  rotateSignupSecret,
  type SignupEndpoint,
  type SignupEndpointWithSecret,
  type SignupStatus,
  useRefreshSignupEndpoints,
  useSignupEndpoints,
  useSignups,
} from '@/api/newsletterSignup';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { useFormatTime } from '@/features/newsletter/EspStatusCard';
import { SecretOnceDialog } from '@/features/newsletter/SecretOnceDialog';
import { SignupEndpointDialog } from '@/features/newsletter/SignupEndpointDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import './settings.css';
import './newsletter-esp.css';

const STATUS_KEYS = {
  received: 'newsletterSignup.status.received',
  doi_started: 'newsletterSignup.status.doi_started',
  confirmed: 'newsletterSignup.status.confirmed',
  expired: 'newsletterSignup.status.expired',
  rejected: 'newsletterSignup.status.rejected',
  failed: 'newsletterSignup.status.failed',
} as const satisfies Record<SignupStatus, string>;

/** A signup's machine reason ("esp:auth_failed") in words, by its part before the colon. */
const REASON_KEYS = {
  honeypot: 'newsletterSignup.reasons.honeypot',
  invalid_email: 'newsletterSignup.reasons.invalid_email',
  rate_limited: 'newsletterSignup.reasons.rate_limited',
  payload_unreadable: 'newsletterSignup.reasons.payload_unreadable',
  esp_not_connected: 'newsletterSignup.reasons.esp_not_connected',
  esp: 'newsletterSignup.reasons.esp',
} as const;

function reasonKey(error: string) {
  const prefix = error.split(':')[0] ?? '';
  return Object.hasOwn(REASON_KEYS, prefix)
    ? REASON_KEYS[prefix as keyof typeof REASON_KEYS]
    : 'newsletterSignup.reasons.other';
}

/** A secret to show once, in this page's state only: never in the query cache. */
type Revealed = { name: string; secret: string; previousValidUntil: string | null };

/**
 * Inställningar → Nyhetsbrev → Anmälningsformulär (#147), admins only: the endpoints the
 * organization's website posts newsletter signups to (#143). The ESP sends the
 * confirmation on the subscriber's own request; the CRM never does (R1). The log shows
 * how each signup went and links the contact by name: no address is shown anywhere.
 */
export function NewsletterSignupPage() {
  const { t } = useTranslation();
  const endpoints = useSignupEndpoints();
  const formatTime = useFormatTime();
  const [creating, setCreating] = useState(false);
  const [revealed, setRevealed] = useState<Revealed | null>(null);

  function reveal({ endpoint, secret }: SignupEndpointWithSecret) {
    setRevealed({
      name: endpoint.name,
      secret,
      previousValidUntil: endpoint.previous_secret_valid_until
        ? formatTime(endpoint.previous_secret_valid_until)
        : null,
    });
  }

  return (
    <>
      <PageHeader title={t('newsletterSignup.title')} />
      <p className="settings-form__hint">{t('newsletterSignup.intro')}</p>
      {endpoints.isPending && <p>{t('common.loading')}</p>}
      {endpoints.isError && <p role="alert">{t('errors.generic')}</p>}
      {endpoints.data?.length === 0 && <p>{t('newsletterSignup.empty')}</p>}
      {endpoints.data?.map((endpoint) => (
        <EndpointCard key={endpoint.id} endpoint={endpoint} onRotated={reveal} />
      ))}
      <div className="settings-form__actions">
        <button type="button" className="button button--primary" onClick={() => setCreating(true)}>
          {t('newsletterSignup.new')}
        </button>
      </div>
      {creating && (
        <SignupEndpointDialog
          onClose={() => setCreating(false)}
          onCreated={(result) => {
            setCreating(false);
            reveal(result);
          }}
        />
      )}
      {revealed && (
        <SecretOnceDialog
          name={revealed.name}
          secret={revealed.secret}
          previousValidUntil={revealed.previousValidUntil}
          onClose={() => setRevealed(null)}
        />
      )}
    </>
  );
}

function EndpointCard({
  endpoint,
  onRotated,
}: {
  endpoint: SignupEndpoint;
  onRotated: (result: SignupEndpointWithSecret) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshSignupEndpoints();
  const formatTime = useFormatTime();
  const titleId = useId();
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  async function rotate() {
    setBusy(true);
    try {
      const result = await rotateSignupSecret(organization.slug, endpoint.id);
      setConfirming(false);
      await refresh();
      onRotated(result);
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="settings-form esp-card" aria-labelledby={titleId}>
      <h2 id={titleId}>
        {endpoint.name}
        {!endpoint.is_active && (
          <span className="settings-form__hint"> ({t('newsletterSignup.inactive')})</span>
        )}
      </h2>
      <dl className="esp-card__facts">
        <dt>{t('newsletterSignup.url')}</dt>
        <dd>
          <code>{endpoint.url}</code>
        </dd>
        <dt>{t('newsletterSignup.form.consentText')}</dt>
        <dd>
          <blockquote className="signup-consent">{endpoint.consent_text}</blockquote>
          <span className="settings-form__hint">
            {t('newsletterSignup.version', { version: endpoint.consent_text_version })}
          </span>
        </dd>
        <dt>{t('newsletterSignup.form.template')}</dt>
        <dd>{endpoint.doi_template_ref}</dd>
        <dt>{t('newsletterSignup.form.redirect')}</dt>
        <dd>{endpoint.redirect_url}</dd>
        {endpoint.previous_secret_valid_until && (
          <>
            <dt>{t('newsletterSignup.previousSecret')}</dt>
            <dd>
              {t('newsletterSignup.previousSecretUntil', {
                time: formatTime(endpoint.previous_secret_valid_until),
              })}
            </dd>
          </>
        )}
      </dl>
      <div className="settings-form__actions">
        <button
          type="button"
          className="button"
          aria-label={t('newsletterSignup.editNamed', { name: endpoint.name })}
          onClick={() => setEditing(true)}
        >
          {t('newsletterSignup.editShort')}
        </button>
        <button type="button" className="button" onClick={() => setConfirming(true)}>
          {t('newsletterSignup.rotate.button')}
        </button>
      </div>
      <SignupLog endpointId={endpoint.id} />
      {editing && (
        <SignupEndpointDialog
          endpoint={endpoint}
          onClose={() => setEditing(false)}
          onCreated={() => setEditing(false)}
        />
      )}
      {confirming && (
        <ConfirmMailDialog
          title={t('newsletterSignup.rotate.title', { name: endpoint.name })}
          text={t('newsletterSignup.rotate.text')}
          confirmLabel={t('newsletterSignup.rotate.button')}
          busy={busy}
          onConfirm={() => void rotate()}
          onCancel={() => setConfirming(false)}
        />
      )}
    </section>
  );
}

function SignupLog({ endpointId }: { endpointId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const signups = useSignups(endpointId);
  const formatTime = useFormatTime();
  const caption = t('newsletterSignup.log.title');

  if (signups.isPending) return <p>{t('common.loading')}</p>;
  if (signups.isError) return <p role="alert">{t('errors.generic')}</p>;
  return (
    <>
      <h3>{caption}</h3>
      {signups.data.length === 0 ? (
        <p>{t('newsletterSignup.log.empty')}</p>
      ) : (
        <table className="esp-segments" aria-label={caption}>
          <thead>
            <tr>
              <th scope="col">{t('newsletterSignup.log.time')}</th>
              <th scope="col">{t('newsletterSignup.log.status')}</th>
              <th scope="col">{t('newsletterSignup.log.contact')}</th>
            </tr>
          </thead>
          <tbody>
            {signups.data.map((signup) => (
              <tr key={signup.id}>
                <td>{formatTime(signup.received_at)}</td>
                <td>
                  {t(STATUS_KEYS[signup.status])}
                  {signup.error && (
                    <span className="settings-form__hint"> ({t(reasonKey(signup.error))})</span>
                  )}
                </td>
                <td>
                  {signup.person_id ? (
                    <Link to={`/o/${organization.slug}/people/${signup.person_id}`}>
                      {signup.person_name ?? t('newsletterSignup.log.unnamed')}
                    </Link>
                  ) : (
                    '–'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
