import { useTranslation } from 'react-i18next';
import { Navigate } from 'react-router';

import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, startOrganization, useMyOrganizations } from '@/org/useOrg';

/** `/`: to the last active (or first) organization, or to /no-organization. */
export function StartRedirect() {
  const { t } = useTranslation();
  const mine = useMyOrganizations();

  if (mine.isPending) {
    return (
      <main className="placeholder">
        <RouteSkeleton />
      </main>
    );
  }
  if (mine.isError) {
    return (
      <main className="placeholder state" role="alert">
        <p>{mine.error instanceof ApiError ? errorMessage(mine.error) : t('errors.generic')}</p>
        <button type="button" className="button" onClick={() => void mine.refetch()}>
          {t('common.retry')}
        </button>
      </main>
    );
  }

  const org = startOrganization(mine.data);
  return <Navigate replace to={org ? orgPath(org.slug) : '/no-organization'} />;
}
