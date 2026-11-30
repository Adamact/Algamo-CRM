import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router';

import {
  acceptInvitation,
  fetchInvitation,
  INVITE_TOKEN_KEY,
  type InvitationInfo,
  microsoftJoinUrl,
  registerAndJoin,
} from '@/api/join';
import { api, ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { loginPath, useSession } from '@/lib/session';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { orgPath } from '@/org/useOrg';
import { roleLabel } from '@/org/roles';

import './LoginPage.css';

function useJoinError() {
  const { t } = useTranslation();
  return (error: unknown): string => {
    if (error instanceof ApiError) {
      if (error.code === 'invitation_invalid') return t('join.invalid');
      if (error.code === 'rate_limited') return t('auth.tooManyAttempts');
      if (error.code === 'password_too_short') return t('join.passwordHint');
      if (error.code === 'account_exists') return t('join.accountExists');
      return errorMessage(error);
    }
    return t('errors.generic');
  };
}

/** `/invite/:token`: join an organization with the current account, Microsoft or a new one. */
export function AcceptInvitationPage() {
  const { t } = useTranslation();
  const { token = '' } = useParams();
  const [searchParams] = useSearchParams();
  const returnedWith = searchParams.get('error');
  useDocumentTitle(t('join.pageTitle'));

  // Kept for the trip to Microsoft and back (/invite-return); never sent anywhere else.
  useEffect(() => {
    try {
      window.sessionStorage.setItem(INVITE_TOKEN_KEY, token);
    } catch {
      // Without sessionStorage, "Gå med med Microsoft" ends on the generic message.
    }
  }, [token]);

  const invitation = useQuery({
    queryKey: ['invitation', token],
    queryFn: () => fetchInvitation(token),
    retry: false,
  });
  const session = useSession();

  let body;
  if (invitation.isPending || session.isPending) {
    body = <p>{t('common.loading')}</p>;
  } else if (invitation.isError) {
    body = (
      <p className="login__error" role="alert">
        {invitation.error instanceof ApiError && invitation.error.code === 'rate_limited'
          ? t('auth.tooManyAttempts')
          : t('join.invalid')}
      </p>
    );
  } else if (session.data) {
    body = <SignedIn token={token} info={invitation.data} userEmail={session.data.user.email} />;
  } else {
    body = <SignedOut token={token} info={invitation.data} returnedWith={returnedWith} />;
  }

  return (
    <main className="login">
      <div className="login__card">
        <h1 className="login__title">
          {invitation.data
            ? t('join.title', { org: invitation.data.organization.name })
            : t('join.pageTitle')}
        </h1>
        {body}
      </div>
    </main>
  );
}

function SignedIn({
  token,
  info,
  userEmail,
}: {
  token: string;
  info: InvitationInfo;
  userEmail: string;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const messageFor = useJoinError();
  const [error, setError] = useState<string | null>(null);
  const [mismatch, setMismatch] = useState(false);
  const [alreadyIn, setAlreadyIn] = useState(false);
  const [busy, setBusy] = useState(false);
  const org = info.organization.name;

  async function join() {
    setBusy(true);
    setError(null);
    try {
      const result = await acceptInvitation(token);
      await queryClient.invalidateQueries({ queryKey: ['me', 'organizations'] });
      if (result.already_member) setAlreadyIn(true);
      else await navigate(orgPath(result.organization_slug), { replace: true });
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'invitation_email_mismatch') {
        setMismatch(true);
      } else {
        setError(messageFor(caught));
      }
    } finally {
      setBusy(false);
    }
  }

  async function switchAccount() {
    await api('/auth/logout', { method: 'POST' }).catch(() => undefined);
    queryClient.clear();
    window.location.reload();
  }

  if (alreadyIn) {
    return (
      <>
        <p>{t('join.alreadyMember', { org })}</p>
        <Link className="login__submit login__link-button" to={orgPath(info.organization.slug)}>
          {t('join.openOrg', { org })}
        </Link>
      </>
    );
  }

  return (
    <>
      <p>{t('join.asRole', { org, role: roleLabel(info.role) })}</p>
      {mismatch ? (
        <>
          <p className="login__error" role="alert">
            {t('join.mismatch', { invited: info.email, current: userEmail })}
          </p>
          <button type="button" className="login__submit" onClick={() => void switchAccount()}>
            {t('join.switchAccount')}
          </button>
        </>
      ) : (
        <button type="button" className="login__submit" disabled={busy} onClick={() => void join()}>
          {t('join.confirm', { org, role: roleLabel(info.role) })}
        </button>
      )}
      {error && (
        <p className="login__error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

function SignedOut({
  token,
  info,
  returnedWith,
}: {
  token: string;
  info: InvitationInfo;
  returnedWith: string | null;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const messageFor = useJoinError();
  const ids = { name: useId(), password: useId() };
  const adminConsent = returnedWith === 'admin_consent_required';
  const [creating, setCreating] = useState(adminConsent);
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const org = info.organization.name;

  async function onCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password.length < 12) {
      setError(t('join.passwordHint'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await registerAndJoin(token, { display_name: name.trim(), password });
      queryClient.clear();
      await navigate(orgPath(result.organization_slug), { replace: true });
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.code === 'account_exists'
          ? t('join.accountExists', { email: info.email })
          : messageFor(caught),
      );
      setBusy(false);
    }
  }

  return (
    <>
      <p>{t('join.asRole', { org, role: roleLabel(info.role) })}</p>
      {returnedWith && (
        <p className="login__error" role="alert">
          {adminConsent
            ? t('join.adminConsent')
            : returnedWith === 'invitation_email_mismatch'
              ? t('join.mismatchMicrosoft')
              : returnedWith === 'invitation_invalid'
                ? t('join.invalid')
                : t('join.failed')}
        </p>
      )}
      <div className="login__form">
        {info.microsoft && !adminConsent && (
          <a className="login__microsoft" href={microsoftJoinUrl(token)}>
            {t('join.microsoft')}
          </a>
        )}
        <Link className="login__link-button" to={loginPath(`/invite/${token}`)}>
          {t('join.signIn')}
        </Link>
        {!creating && (
          <button type="button" onClick={() => setCreating(true)}>
            {t('join.createAccount')}
          </button>
        )}
      </div>
      {creating && (
        <form className="login__form login__create" onSubmit={onCreate} noValidate>
          <p>{t('join.emailFixed', { email: info.email })}</p>
          <label htmlFor={ids.name}>{t('join.name')}</label>
          <input
            id={ids.name}
            type="text"
            autoComplete="name"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <label htmlFor={ids.password}>{t('join.password')}</label>
          <input
            id={ids.password}
            type="password"
            autoComplete="new-password"
            value={password}
            aria-describedby={`${ids.password}-hint`}
            onChange={(event) => setPassword(event.target.value)}
          />
          <span id={`${ids.password}-hint`} className="login__hint">
            {t('join.passwordHint')}
          </span>
          {error && (
            <p className="login__error" role="alert">
              {error}
            </p>
          )}
          <button
            className="login__submit"
            type="submit"
            disabled={busy || !name.trim() || !password}
          >
            {t('join.createAndJoin')}
          </button>
        </form>
      )}
    </>
  );
}
