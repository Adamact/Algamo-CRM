import { useTranslation } from 'react-i18next';
import { Link, Outlet, useParams } from 'react-router';

import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { OrgReactContext, useOrgContextQuery } from '@/org/useOrg';

function OrgProblem({ message }: { message: string }) {
  const { t } = useTranslation();
  useDocumentTitle(message);
  return (
    <main className="placeholder state" role="alert">
      <h1>{message}</h1>
      <Link to="/" className="button">
        {t('errors.backHome')}
      </Link>
    </main>
  );
}

/**
 * `/o/:orgSlug/*`: loads the organization context and provides `useOrg()`. Only UX: the
 * API checks the membership on every request (`get_org_context`).
 */
export function OrgLayout() {
  const { t } = useTranslation();
  const { orgSlug = '' } = useParams();
  const context = useOrgContextQuery(orgSlug);

  if (context.isPending) {
    return (
      <main className="placeholder">
        <RouteSkeleton />
      </main>
    );
  }

  if (context.isError) {
    const error = context.error;
    if (error instanceof ApiError && error.status === 404) {
      return <OrgProblem message={t('tenancy.notFound')} />;
    }
    if (error instanceof ApiError && error.code === 'membership_deactivated') {
      const org =
        typeof error.details.organization_name === 'string' ? error.details.organization_name : '';
      return <OrgProblem message={t('tenancy.membershipDeactivated', { org })} />;
    }
    return (
      <main className="placeholder state" role="alert">
        <p>{error instanceof ApiError ? errorMessage(error) : t('errors.generic')}</p>
        <button type="button" className="button" onClick={() => void context.refetch()}>
          {t('common.retry')}
        </button>
      </main>
    );
  }

  return (
    <OrgReactContext.Provider value={context.data}>
      <Outlet />
    </OrgReactContext.Provider>
  );
}
