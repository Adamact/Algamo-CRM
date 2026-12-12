import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, Outlet, useLocation } from 'react-router';

import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { applyLocale, resolveLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { loginPath, useSession } from '@/lib/session';
import { applyUiFont, DEFAULT_UI_FONT, isUiFont } from '@/lib/uiFont';

/** Renders the child routes for a signed-in user; anyone else goes to /login. */
export function RequireSession() {
  const { t } = useTranslation();
  const location = useLocation();
  const session = useSession();

  // The account's font wins over the one this device remembered (main.tsx).
  const uiFont = session.data?.user.ui_font;
  const signedIn = session.isSuccess;
  useEffect(() => {
    if (signedIn) applyUiFont(isUiFont(uiFont) ? uiFont : DEFAULT_UI_FONT);
  }, [signedIn, uiFont]);

  // The user's own language (#134) also outside an organization. Without a choice, the
  // organization's standard language is applied by OrgLayout.
  const userLocale = session.data?.user.locale;
  useEffect(() => {
    if (userLocale) applyLocale(resolveLocale(userLocale));
  }, [userLocale]);

  if (session.isPending) {
    return (
      <main className="placeholder">
        <RouteSkeleton />
      </main>
    );
  }

  if (session.isError) {
    const error = session.error;
    if (error instanceof ApiError && error.status === 401) {
      return (
        <Navigate replace to={loginPath(location.pathname + location.search + location.hash)} />
      );
    }
    return (
      <main className="placeholder" role="alert">
        <p>{error instanceof ApiError ? errorMessage(error) : t('errors.generic')}</p>
        <button type="button" onClick={() => void session.refetch()}>
          {t('common.retry')}
        </button>
      </main>
    );
  }

  return <Outlet />;
}
