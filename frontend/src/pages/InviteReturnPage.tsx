import { useTranslation } from 'react-i18next';
import { Navigate, useSearchParams } from 'react-router';

import { INVITE_TOKEN_KEY } from '@/api/join';

import './LoginPage.css';

function storedToken(): string | null {
  try {
    return window.sessionStorage.getItem(INVITE_TOKEN_KEY);
  } catch {
    return null;
  }
}

/**
 * Back from Microsoft when joining failed (`/invite-return?error=<code>`): the server never
 * holds the link token, so the invite page left it in sessionStorage.
 */
export function InviteReturnPage() {
  const { t } = useTranslation();
  const [searchParams] = useSearchParams();
  const token = storedToken();
  if (token) {
    const error = searchParams.get('error');
    const query = error ? `?${new URLSearchParams({ error }).toString()}` : '';
    return <Navigate replace to={`/invite/${encodeURIComponent(token)}${query}`} />;
  }
  return (
    <main className="login">
      <div className="login__card">
        <p className="login__error" role="alert">
          {t('join.invalid')}
        </p>
      </div>
    </main>
  );
}
