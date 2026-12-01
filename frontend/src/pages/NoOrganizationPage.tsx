import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useLogout, useSession } from '@/lib/session';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

/** A signed-in user without any active membership. */
export function NoOrganizationPage() {
  const { t } = useTranslation();
  const logout = useLogout();
  const session = useSession();
  useDocumentTitle(t('tenancy.noOrganizationTitle'));
  return (
    <main className="placeholder state">
      <h1>{t('tenancy.noOrganizationTitle')}</h1>
      <p>{t('tenancy.noOrganization')}</p>
      {session.data?.is_platform_admin && (
        <p>
          <Link to="/admin/organizations">{t('admin.firstRun')}</Link>
        </p>
      )}
      <button type="button" className="button" onClick={() => void logout()}>
        {t('auth.signOut')}
      </button>
    </main>
  );
}
