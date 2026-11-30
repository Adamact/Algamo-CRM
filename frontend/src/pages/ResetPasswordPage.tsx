import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router';

import { resetPassword } from '@/api/join';
import { ApiError } from '@/lib/api';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import './LoginPage.css';

/** `/reset-password/:token`: a new password with an admin-made link (#25). */
export function ResetPasswordPage() {
  const { t } = useTranslation();
  const { token = '' } = useParams();
  useDocumentTitle(t('reset.title'));
  const ids = { password: useId(), repeat: useId() };
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password.length < 12) return setError(t('reset.tooShort'));
    if (password !== repeat) return setError(t('reset.mismatch'));
    setBusy(true);
    setError(null);
    try {
      await resetPassword(token, password);
      setDone(true);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'rate_limited') {
        setError(t('auth.tooManyAttempts'));
      } else if (caught instanceof ApiError && caught.code.startsWith('password_')) {
        setError(t('reset.tooShort'));
      } else {
        setError(t('reset.invalid'));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <div className="login__card">
        <h1 className="login__title">{t('reset.title')}</h1>
        {done ? (
          <>
            <p role="status">{t('reset.done')}</p>
            <Link className="login__submit login__link-button" to="/login">
              {t('reset.toLogin')}
            </Link>
          </>
        ) : (
          <form className="login__form" onSubmit={onSubmit} noValidate>
            <label htmlFor={ids.password}>{t('reset.password')}</label>
            <input
              id={ids.password}
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
            <label htmlFor={ids.repeat}>{t('reset.repeat')}</label>
            <input
              id={ids.repeat}
              type="password"
              autoComplete="new-password"
              value={repeat}
              onChange={(event) => setRepeat(event.target.value)}
            />
            {error && (
              <p className="login__error" role="alert">
                {error}
              </p>
            )}
            <button className="login__submit" type="submit" disabled={busy || !password}>
              {t('reset.save')}
            </button>
          </form>
        )}
      </div>
    </main>
  );
}
