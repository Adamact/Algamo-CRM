import { useTranslation } from 'react-i18next';
import { Navigate, Outlet, useLocation } from 'react-router';

import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { loginPath, useSession } from '@/lib/session';

/** Renders the child routes for a signed-in user; anyone else goes to /login. */
export function RequireSession() {
  const { t } = useTranslation();
  const location = useLocation();
  const session = useSession();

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
