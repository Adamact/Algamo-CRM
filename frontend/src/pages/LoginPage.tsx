import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useSearchParams } from 'react-router';

import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { repositoryFileUrl } from '@/lib/repository';
import {
  googleStartUrl,
  login,
  microsoftStartUrl,
  SESSION_QUERY_KEY,
  safeReturnTo,
  testLogin,
  useAuthOptions,
} from '@/lib/session';

import './LoginPage.css';

function useLoginMessage() {
  const { t } = useTranslation();
  return (error: unknown): string => {
    if (error instanceof ApiError) {
      if (error.code === 'invalid_credentials') return t('auth.invalidCredentials');
      if (error.code === 'login_locked') {
        const minutes = Number(error.details.retry_after_minutes ?? 15);
        return t('auth.locked', { count: minutes });
      }
      if (error.code === 'rate_limited') return t('auth.tooManyAttempts');
      return errorMessage(error);
    }
    return t('errors.generic');
  };
}

/** Instructions for an IT admin whose tenant requires admin consent (#7). */
const ADMIN_CONSENT_DOC_URL = repositoryFileUrl('docs/entra-admin-consent.md');

/**
 * `/login?error=<code>` after a failed Microsoft or Google sign-in (codes from the
 * callbacks, src/crm/api/auth_microsoft.py and auth_google.py).
 */
function SignInError({ code }: { code: string }) {
  const { t } = useTranslation();
  let message: string;
  // Google (#124): linked only to an existing account or a pending invitation.
  if (code === 'no_invitation') message = t('auth.googleNoInvitation');
  else if (code === 'google_unverified_email') message = t('auth.googleUnverifiedEmail');
  // A consumer Google account on an address Google cannot vouch for, such as a work address.
  else if (code === 'google_unverified_domain') message = t('auth.googleUnverifiedDomain');
  else if (code.startsWith('google_')) message = t('auth.googleFailed');
  else if (code === 'no_account') message = t('auth.microsoftNoAccount');
  else if (code === 'unverified_email') message = t('auth.microsoftUnverifiedEmail');
  else if (code === 'consent_required') message = t('auth.microsoftConsentRequired');
  else message = t('auth.microsoftFailed');
  return (
    <p className="login__error" role="alert">
      {message}
      {code === 'consent_required' && (
        <>
          {' '}
          <a href={ADMIN_CONSENT_DOC_URL} target="_blank" rel="noreferrer">
            {t('auth.microsoftAdminInstructions')}
          </a>
        </>
      )}
    </p>
  );
}

export function LoginPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const options = useAuthOptions();
  const signInError = searchParams.get('error');
  const returnTo = searchParams.get('return_to');
  const messageFor = useLoginMessage();
  const ids = { email: useId(), password: useId(), testEmail: useId() };

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [testEmail, setTestEmail] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function signIn(attempt: () => Promise<void>) {
    setPending(true);
    setError(null);
    try {
      await attempt();
      // The cached 401 belongs to the anonymous visitor.
      queryClient.removeQueries({ queryKey: SESSION_QUERY_KEY });
      await navigate(safeReturnTo(searchParams.get('return_to')), { replace: true });
    } catch (caught) {
      setError(messageFor(caught));
      setPending(false);
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void signIn(() => login(email, password));
  }

  function onTestSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void signIn(() => testLogin(testEmail));
  }

  return (
    <main className="login">
      <div className="login__card">
        <h1 className="login__title">{t('auth.loginTitle')}</h1>
        {signInError && <SignInError code={signInError} />}
        {options.data?.microsoft && (
          <a className="login__microsoft" href={microsoftStartUrl(returnTo)}>
            {t('auth.microsoftSignIn')}
          </a>
        )}
        {/* Hidden until GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are set (#124). */}
        {options.data?.google && (
          <a className="login__google" href={googleStartUrl(returnTo)}>
            {t('auth.googleSignIn')}
          </a>
        )}
        {(options.data?.microsoft || options.data?.google) && (
          <p className="login__divider">
            <span>{t('auth.or')}</span>
          </p>
        )}
        <form className="login__form" onSubmit={onSubmit} noValidate>
          <label htmlFor={ids.email}>{t('auth.email')}</label>
          <input
            id={ids.email}
            name="email"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <label htmlFor={ids.password}>{t('auth.password')}</label>
          <input
            id={ids.password}
            name="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {error && (
            <p className="login__error" role="alert">
              {error}
            </p>
          )}
          <button className="login__submit" type="submit" disabled={pending || !email || !password}>
            {pending ? t('auth.signingIn') : t('auth.signIn')}
          </button>
          {/* The CRM never emails reset links (R1): an admin makes one. */}
          <p className="login__hint">{t('auth.forgotPassword')}</p>
        </form>

        {options.data?.test_login && (
          <section className="login__test" aria-labelledby={`${ids.testEmail}-title`}>
            <h2 id={`${ids.testEmail}-title`}>{t('auth.testLoginTitle')}</h2>
            <p>{t('auth.testLoginHint')}</p>
            <form className="login__form" onSubmit={onTestSubmit} noValidate>
              <label htmlFor={ids.testEmail}>{t('auth.email')}</label>
              <input
                id={ids.testEmail}
                name="test-email"
                type="email"
                required
                value={testEmail}
                onChange={(event) => setTestEmail(event.target.value)}
              />
              <button type="submit" disabled={pending || !testEmail}>
                {t('auth.testLoginSubmit')}
              </button>
            </form>
          </section>
        )}
      </div>
    </main>
  );
}
